"""Comparison page only: a native gemini-3.8-live session fed the same mic audio as our pipeline.

Its audio output is received (and billed) but only sent to the browser while the user has selected
this column to listen to; otherwise the browser just gets transcripts and per-turn stats. Real token usage is logged to its own file so the cost comparison isn't an estimate.

  live_full  : gets ALL mic audio (how Live is normally used, Google's VAD decides turns)
  live_gated : gets only the audio our client VAD gate lets through (same as our STT)
"""
import asyncio
import contextlib
import logging
import time
from functools import reduce

from google.genai import types

from config import LIVE_MODEL, LIVE_SYSTEM, STT_SAMPLE_RATE, client
from usage import add_usage, cost_inr_live, usage_of_live, write_log

log = logging.getLogger("compare")

LOG_FILES = {"live_full": "gemini-3.8-live_full.log", "live_gated": "gemini-3.8-live_gated.log"}


class LiveCompare:
    def __init__(self, name: str, session_id: str, send_json, voice_end_before, send_audio, listening):
        """send_json(obj) / send_audio(pcm): to the browser. voice_end_before(t): when the user stopped
        speaking, latest client-VAD voice end <= t (same reference our pipeline uses).
        listening(): True while the browser has this column unmuted."""
        self.send_audio_out = send_audio
        self.listening = listening
        self.name = name
        self.session_id = session_id
        self.send_json = send_json
        self.voice_end_before = voice_end_before
        self.started = time.perf_counter()
        self.audio_bytes = 0
        self.turns: list[dict] = []
        self.out: asyncio.Queue = asyncio.Queue()
        self.ready = False
        self.task = asyncio.create_task(self._run())

    # ---------- input ----------
    def send_audio(self, pcm: bytes):
        if self.ready:  # audio before the session is connected is dropped
            self.audio_bytes += len(pcm)
            self.out.put_nowait(pcm)

    def end_stream(self):
        if self.ready:
            self.out.put_nowait(None)  # -> audio_stream_end

    # ---------- session ----------
    async def _run(self):
        config = types.LiveConnectConfig(
            response_modalities=["AUDIO"],
            input_audio_transcription=types.AudioTranscriptionConfig(),
            output_audio_transcription=types.AudioTranscriptionConfig(),
            system_instruction=LIVE_SYSTEM,  # same prompt as our pipeline
        )
        try:
            async with client.aio.live.connect(model=LIVE_MODEL, config=config) as s:
                self.ready = True
                sender = asyncio.create_task(self._send_loop(s))
                try:
                    await self._recv_loop(s)
                finally:
                    sender.cancel()
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.exception("%s session failed", self.name)
            await self._emit({"event": "error", "message": str(e)})

    async def _send_loop(self, s):
        while True:
            pcm = await self.out.get()
            if pcm is None:
                await s.send_realtime_input(audio_stream_end=True)
            else:
                await s.send_realtime_input(audio=types.Blob(
                    data=pcm, mime_type=f"audio/pcm;rate={STT_SAMPLE_RATE}"))

    async def _recv_loop(self, s):
        turn = self._new_turn()
        while True:
            async for m in s.receive():
                if m.usage_metadata:  # one per turn, includes the re-billed context
                    turn["usage"] = usage_of_live(m.usage_metadata)
                sc = m.server_content
                if not sc:
                    continue
                if sc.input_transcription and sc.input_transcription.text:
                    turn["user"] += sc.input_transcription.text
                    await self._emit({"event": "user", "text": sc.input_transcription.text})
                if sc.output_transcription and sc.output_transcription.text:
                    turn["reply"] += sc.output_transcription.text
                    await self._emit({"event": "bot", "text": sc.output_transcription.text})
                if sc.model_turn:
                    for p in sc.model_turn.parts or []:
                        if not (p.inline_data and p.inline_data.data):
                            continue
                        if turn["first_audio_t"] is None:
                            turn["first_audio_t"] = time.perf_counter()
                        if self.listening():  # PCM16 24 kHz, same format as our TTS
                            with contextlib.suppress(Exception):
                                await self.send_audio_out(p.inline_data.data)
                if sc.interrupted:
                    turn["status"] = "interrupted"
                    await self._emit({"event": "interrupted"})
                if sc.turn_complete:
                    await self._finish(turn)
                    turn = self._new_turn()

    @staticmethod
    def _new_turn() -> dict:
        return {"user": "", "reply": "", "first_audio_t": None, "usage": {}, "status": "ok",
                "t_start": time.perf_counter()}

    async def _finish(self, turn: dict):
        t_audio = turn["first_audio_t"]
        voice_end = self.voice_end_before(t_audio) if t_audio else None
        first_ms = int((t_audio - voice_end) * 1000) if voice_end else None
        inr = cost_inr_live(LIVE_MODEL, turn["usage"])
        record = {
            "type": "live_turn",
            "pipeline": self.name,
            "model": LIVE_MODEL,
            "session": self.session_id,
            "turn": len(self.turns) + 1,
            "status": turn["status"],
            "user_text": turn["user"].strip(),
            "reply_text": turn["reply"].strip(),
            # first audio measured from when the user stopped speaking (client VAD), like ours
            "ms": {"first_audio_from_voice_end": first_ms},
            "tokens": turn["usage"],
            "cost_inr": {"total": inr},
        }
        self.turns.append(record)
        write_log(record, LOG_FILES[self.name])
        await self._emit({"event": "turn", "first_audio_ms": first_ms, "inr": inr,
                          "status": turn["status"], "tokens": turn["usage"]})

    async def _emit(self, obj: dict):
        with contextlib.suppress(Exception):
            await self.send_json({"type": "cmp", "pipeline": self.name, **obj})

    # ---------- end ----------
    async def close(self):
        self.task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await self.task
        duration_s = time.perf_counter() - self.started
        audio_min = self.audio_bytes / (STT_SAMPLE_RATE * 2) / 60
        firsts = [t["ms"]["first_audio_from_voice_end"] for t in self.turns
                  if t["ms"]["first_audio_from_voice_end"] is not None]
        total = round(sum(t["cost_inr"]["total"] for t in self.turns), 5)
        write_log({
            "type": "live_session",
            "pipeline": self.name,
            "model": LIVE_MODEL,
            "session": self.session_id,
            "duration_s": round(duration_s, 1),
            "turns": len(self.turns),
            "audio_min_sent": round(audio_min, 3),
            "sent_ratio": round(audio_min * 60 / duration_s, 3) if duration_s else None,
            "tokens": reduce(add_usage, (t["tokens"] for t in self.turns), {}),
            "cost_inr": {"total": total},
            "per_min_inr": round(total / (duration_s / 60), 4) if duration_s else None,
            "avg_first_audio_ms": int(sum(firsts) / len(firsts)) if firsts else None,
        }, LOG_FILES[self.name])

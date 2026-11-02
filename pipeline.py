"""Live mode: browser mic -> transcribe-live -> flash-lite -> flash-lite-tts -> browser speaker.

Protocol on WS /live
  browser -> server : binary = PCM16 mono 16 kHz chunks (~100 ms)
                      text   = {"type": "mute"} | {"type": "unmute"}
  server -> browser : binary = PCM16 mono 24 kHz TTS audio
                      text   = {"type": "interim"|"final", "text": ...}
                               {"type": "bot_start"} {"type": "llm_delta", "text": ...}
                               {"type": "bot_end"} {"type": "interrupted"} {"type": "error", ...}
"""
import asyncio
import contextlib
import json
import logging
import re
import time
import uuid
from functools import reduce

from fastapi import WebSocket, WebSocketDisconnect
from google.genai import types

from config import LIVE_SYSTEM, LLM_MODEL, STT_LIVE_MODEL, STT_SAMPLE_RATE, TTS_MODEL
from llm import model_step, stream_reply, user_step
from stt import live_connect
from tts import stream_speech
from usage import add_usage, cost_inr, cost_inr_minutes, write_log

log = logging.getLogger("live")

# End of sentence (incl. Hindi/Tamil danda) followed by space, or a newline
_SENTENCE_END = re.compile(r"(?<=[.!?।])\s+|\n+")
_MIN_CHUNK = 12  # don't spend a TTS call on tiny fragments like "Ok."

# First chunk of a reply is sent early so speech starts ASAP:
# at the first , ; : (after >= _FIRST_MIN_WORDS words) or after _FIRST_MAX_WORDS words.
_FIRST_MIN_WORDS = 3
_FIRST_MAX_WORDS = 6
_CLAUSE_END = re.compile(r"[,;:—]\s")


def split_first_chunk(buf: str) -> tuple[str | None, str]:
    """Return (early first chunk or None, rest)."""
    sentences, rest = split_sentences(buf)
    if sentences:
        return sentences[0], " ".join(sentences[1:] + [rest])
    for m in _CLAUSE_END.finditer(buf):
        head = buf[: m.start() + 1]
        if len(head.split()) >= _FIRST_MIN_WORDS:
            return head.strip(), buf[m.end():]
    words = buf.split(" ")
    # need one extra word so we know the last one is complete
    if len(words) > _FIRST_MAX_WORDS:
        return " ".join(words[:_FIRST_MAX_WORDS]).strip(), " ".join(words[_FIRST_MAX_WORDS:])
    return None, buf


def split_sentences(buf: str) -> tuple[list[str], str]:
    parts = _SENTENCE_END.split(buf)
    rest = parts.pop()  # last part may be unfinished
    out, pending = [], ""
    for p in parts:
        pending = f"{pending} {p}".strip()
        if len(pending) >= _MIN_CHUNK:
            out.append(pending)
            pending = ""
    if pending:
        rest = f"{pending} {rest}"
    return out, rest


class LiveSession:
    def __init__(self, ws: WebSocket):
        self.ws = ws
        self.history: list[dict] = []
        self.turn: asyncio.Task | None = None
        self.lock = asyncio.Lock()
        # usage / cost tracking
        self.session_id = uuid.uuid4().hex[:8]
        self.started = time.perf_counter()
        self.turn_no = 0
        self.audio_bytes = 0  # mic audio sent to STT
        self.segments = 0  # speech segments sent by the client VAD gate
        self.speech_end_t: float | None = None
        self.stt_usage_raw: dict | None = None
        self.turn_records: list[dict] = []

    async def send_json(self, obj: dict):
        async with self.lock:
            await self.ws.send_text(json.dumps(obj))

    async def send_audio(self, pcm: bytes):
        async with self.lock:
            await self.ws.send_bytes(pcm)

    # ---------- main loop ----------
    async def run(self):
        async with live_connect() as stt:
            stt_task = asyncio.create_task(self._stt_loop(stt))
            muted = False
            stream_open = False  # audio sent since the last audio_stream_end

            async def end_stream():
                # tells STT the speaker stopped -> finalizes the turn immediately (hybrid VAD)
                nonlocal stream_open
                if stream_open:
                    stream_open = False
                    self.speech_end_t = time.perf_counter()
                    await stt.send_realtime_input(audio_stream_end=True)

            try:
                while True:
                    msg = await self.ws.receive()
                    if msg["type"] == "websocket.disconnect":
                        break
                    if msg.get("bytes") is not None:
                        # browser only sends audio while it detects speech (client VAD gate)
                        if not muted:
                            stream_open = True
                            self.audio_bytes += len(msg["bytes"])
                            await stt.send_realtime_input(audio=types.Blob(
                                data=msg["bytes"], mime_type=f"audio/pcm;rate={STT_SAMPLE_RATE}"))
                    elif msg.get("text"):
                        cmd = json.loads(msg["text"]).get("type")
                        if cmd == "speech_start":
                            self.segments += 1
                        elif cmd == "speech_end":
                            await end_stream()
                        elif cmd == "mute" and not muted:
                            muted = True
                            await end_stream()
                        elif cmd == "unmute":
                            muted = False
            except WebSocketDisconnect:
                pass
            finally:
                stt_task.cancel()
                await self._cancel_turn()
                self._log_session()

    def _log_session(self):
        audio_min = self.audio_bytes / (STT_SAMPLE_RATE * 2) / 60
        stt_inr = cost_inr_minutes(STT_LIVE_MODEL, audio_min)
        turns_inr = sum(r["cost_inr"]["total"] for r in self.turn_records)
        firsts = [r["ms"]["first_audio"] for r in self.turn_records if r["ms"].get("first_audio")]
        duration_s = time.perf_counter() - self.started
        write_log({
            "type": "live_session",
            "session": self.session_id,
            "duration_s": round(duration_s, 1),
            "turns": len(self.turn_records),
            "models": {"stt": STT_LIVE_MODEL, "llm": LLM_MODEL, "tts": TTS_MODEL},
            "stt": {"audio_min": round(audio_min, 3), "usage_reported": self.stt_usage_raw,
                    "vad_gate": True, "segments": self.segments,
                    # share of the open-mic time that was actually sent (and billed)
                    "sent_ratio": round(audio_min * 60 / duration_s, 3) if duration_s else None},
            "tokens": {
                "llm": reduce(add_usage, (r["tokens"]["llm"] for r in self.turn_records), {}),
                "tts": reduce(add_usage, (r["tokens"]["tts"] for r in self.turn_records), {}),
            },
            "cost_inr": {"stt": stt_inr, "turns": round(turns_inr, 5),
                         "total": round(stt_inr + turns_inr, 5)},
            "avg_first_audio_ms": int(sum(firsts) / len(firsts)) if firsts else None,
        })

    async def _stt_loop(self, stt):
        last_interim = None
        try:
            while True:
                async for r in stt.receive():
                    if r.usage_metadata:
                        self.stt_usage_raw = r.usage_metadata.model_dump(exclude_none=True, mode="json")
                    sc = r.server_content
                    if not sc:
                        continue
                    interim = sc.interim_input_transcription
                    if interim and interim.text and interim.text.strip():
                        last_interim = time.perf_counter()
                        await self._barge_in()
                        await self.send_json({"type": "interim", "text": interim.text})
                    final = sc.input_transcription
                    if final and final.text and final.text.strip():
                        t_final = time.perf_counter()
                        # how long STT took to finalize after the last word was seen
                        stt_ms = int((t_final - last_interim) * 1000) if last_interim else None
                        if stt_ms is not None:
                            log.info("[timing] stt finalize: %d ms after last interim", stt_ms)
                        if self.speech_end_t:
                            log.info("[timing] stt final: %d ms after client speech_end",
                                     (t_final - self.speech_end_t) * 1000)
                            self.speech_end_t = None
                        last_interim = None
                        await self._barge_in()
                        text = final.text.strip()
                        await self.send_json({"type": "final", "text": text})
                        self.turn = asyncio.create_task(self._respond(text, t_final, stt_ms))
        except asyncio.CancelledError:
            raise
        except Exception as e:  # session closed (e.g. 10 min limit) or API error
            log.exception("STT loop ended")
            with contextlib.suppress(Exception):
                await self.send_json({"type": "error", "message": f"STT: {e}"})

    # ---------- interruption ----------
    async def _cancel_turn(self) -> bool:
        if self.turn and not self.turn.done():
            self.turn.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self.turn
            return True
        return False

    async def _barge_in(self):
        if await self._cancel_turn():
            await self.send_json({"type": "interrupted"})

    # ---------- one bot turn ----------
    async def _respond(self, text: str, t0: float, stt_ms: int | None):
        self.history.append(user_step(text))
        self.turn_no += 1
        reply = ""
        tts_jobs: asyncio.Queue = asyncio.Queue()
        all_jobs: list[asyncio.Task] = []
        ms = lambda: int((time.perf_counter() - t0) * 1000)
        timing = {"stt_finalize": stt_ms}
        llm_usage: dict = {}
        tts_usages: list[dict] = []
        status = "ok"

        def start_tts(sentence: str):
            # Each sentence is synthesized right away (in parallel) but played in order.
            q: asyncio.Queue = asyncio.Queue()
            n = len(all_jobs)  # chunk index (play task is job 0)
            log.info("[timing] %5d ms  tts #%d sent: %r", ms(), n, sentence)
            timing.setdefault("tts_first_sent", ms())
            u: dict = {}
            tts_usages.append(u)

            async def fill():
                first = True
                try:
                    async for chunk in stream_speech(sentence, u):
                        if first:
                            log.info("[timing] %5d ms  tts #%d first audio", ms(), n)
                            first = False
                        q.put_nowait(chunk)
                except Exception:
                    log.exception("TTS failed for: %s", sentence)
                finally:
                    q.put_nowait(None)

            all_jobs.append(asyncio.create_task(fill()))
            tts_jobs.put_nowait(q)

        async def player():
            first = True
            while (q := await tts_jobs.get()) is not None:
                while (chunk := await q.get()) is not None:
                    if first:
                        timing["first_audio"] = ms()
                        log.info("[timing] %5d ms  FIRST AUDIO SENT TO BROWSER", timing["first_audio"])
                        first = False
                    await self.send_audio(chunk)

        play_task = asyncio.create_task(player())
        all_jobs.append(play_task)
        try:
            await self.send_json({"type": "bot_start"})
            buf = ""
            first_sent = False
            async for delta in stream_reply(self.history, LIVE_SYSTEM, llm_usage):
                if not reply:
                    timing["llm_first_token"] = ms()
                    log.info("[timing] %5d ms  llm first token", timing["llm_first_token"])
                reply += delta
                await self.send_json({"type": "llm_delta", "text": delta})
                buf += delta
                if not first_sent:
                    # small early chunk so speech starts right away
                    chunk, buf = split_first_chunk(buf)
                    if chunk is None:
                        continue
                    start_tts(chunk)
                    first_sent = True
                sentences, buf = split_sentences(buf)
                for s in sentences:
                    start_tts(s)
            timing["llm_done"] = ms()
            log.info("[timing] %5d ms  llm done", timing["llm_done"])
            if buf.strip():
                start_tts(buf.strip())
            tts_jobs.put_nowait(None)
            await play_task
            timing["all_audio_sent"] = ms()
            log.info("[timing] %5d ms  all audio sent", timing["all_audio_sent"])
            await self.send_json({"type": "bot_end"})
        except asyncio.CancelledError:
            status = "interrupted"
            raise
        except Exception as e:
            status = f"error: {e}"
            log.exception("turn failed")
            await self.send_json({"type": "error", "message": str(e)})
        finally:
            for t in all_jobs:
                t.cancel()
            if reply:
                self.history.append(model_step(reply))
            self._log_turn(text, reply, status, timing, llm_usage, tts_usages)

    def _log_turn(self, text, reply, status, timing, llm_usage, tts_usages):
        # interrupted calls may never report usage -> counted as {} (unknown)
        tts_usage = reduce(add_usage, tts_usages, {})
        llm_inr = cost_inr(LLM_MODEL, llm_usage)
        tts_inr = cost_inr(TTS_MODEL, tts_usage)
        record = {
            "type": "live_turn",
            "session": self.session_id,
            "turn": self.turn_no,
            "status": status,
            "user_text": text,
            "reply_text": reply,
            "ms": timing,
            "tokens": {"llm": llm_usage, "tts": tts_usage},
            "tts_calls": len(tts_usages),
            "cost_inr": {"llm": llm_inr, "tts": tts_inr, "total": round(llm_inr + tts_inr, 5)},
        }
        self.turn_records.append(record)
        write_log(record)


async def handle_live(ws: WebSocket):
    await ws.accept()
    try:
        await LiveSession(ws).run()
    except Exception as e:
        log.exception("live session failed")
        with contextlib.suppress(Exception):
            await ws.send_text(json.dumps({"type": "error", "message": str(e)}))
            await ws.close()

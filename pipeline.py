"""Live mode: browser mic -> STT -> LLM -> TTS -> browser speaker.

Protocol on WS /live?stt=<id>&llm=<id>&tts=<id>&voice=<name>  (model stack from the UI dropdowns;
missing / unknown -> .env default, see config.stack_from)
  browser -> server : binary = PCM16 mono 16 kHz chunks (~100 ms), only while the user speaks
                      text   = {"type": "speech_start"|"speech_end"|"mute"|"unmute"}
  server -> browser : binary = PCM16 mono 24 kHz TTS audio
                      text   = {"type": "interim"|"final", "text": ...}
                               {"type": "bot_start"} {"type": "llm_delta", "text": ...}
                               (browser holds the text until the first audio plays, then animates it in)
                               {"type": "bot_end"} {"type": "interrupted"} {"type": "error", ...}
"""
import asyncio
import contextlib
import json
import logging
import re
import time
import uuid
from collections import deque
from functools import reduce

from fastapi import WebSocket, WebSocketDisconnect

from config import COMPARE_LIVE_FULL, COMPARE_LIVE_GATED, LIVE_SYSTEM, STT_SAMPLE_RATE, Stack, stack_from
from live_compare import LiveCompare
from llm import model_step, stream_reply, user_step
from llm import warmup as llm_warmup
from stt import live_connect
from tts import SarvamPool, new_tts_turn
from tts import warmup as tts_warmup
from usage import add_usage, cost_inr, cost_inr_minutes, log_name, write_log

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
    def __init__(self, ws: WebSocket, stack: Stack):
        self.ws = ws
        self.stack = stack
        self.log_name = log_name(stack)  # one log file per STT + LLM + TTS combination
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
        # when the user actually stopped speaking (client VAD: speech_end time - silence), for
        # "first sound after the user stopped" comparable across ours and native Live
        self.voice_ends: list[float] = []
        # comparison page only: native Live sessions fed the same mic audio (muted)
        self.compare: dict[str, LiveCompare] = {}
        self.tts_pool: SarvamPool | None = None
        # which pipeline the browser hears ("ours" | "live_full" | "live_gated"); others stay muted
        self.listen = "ours"

    def voice_end_before(self, t: float) -> float | None:
        ends = [v for v in self.voice_ends if v <= t]
        return ends[-1] if ends else None

    async def send_json(self, obj: dict):
        async with self.lock:
            await self.ws.send_text(json.dumps(obj))

    async def _safe_send(self, obj: dict):
        with contextlib.suppress(Exception):  # browser may already be gone
            await self.send_json(obj)

    async def send_audio(self, pcm: bytes):
        async with self.lock:
            await self.ws.send_bytes(pcm)

    # ---------- main loop ----------
    async def run(self):
        warm = asyncio.create_task(self._warmup())  # overlaps with the STT connect
        # Sarvam TTS: keep a connected socket ready for each reply (handshake ~0.5-0.7 s)
        if self.stack.tts_provider == "sarvam":
            self.tts_pool = SarvamPool(self.stack.tts_model)
            self.tts_pool.start()
        log.info("stack: %s", self.stack.ids())
        await self.send_json({"type": "stack", **self.stack.ids()})
        async with live_connect(self.stack) as stt:
            stt_task = asyncio.create_task(self._stt_loop(stt))
            muted = False
            stream_open = False  # audio sent since the last audio_stream_end

            # Normal page: the browser only sends audio while it detects speech (client VAD gate).
            # Comparison page: the browser sends ALL audio + speech_start/end, and the same gate is
            # applied here (with the same ~500 ms pre-roll) so live_full can get everything.
            server_gate = False
            gate_open = False
            pre_roll: deque[bytes] = deque(maxlen=5)

            async def to_gated(pcm: bytes):
                nonlocal stream_open
                stream_open = True
                self.audio_bytes += len(pcm)
                await stt.send_audio(pcm)
                if "live_gated" in self.compare:
                    self.compare["live_gated"].send_audio(pcm)

            async def end_stream():
                # tells STT the speaker stopped (Gemini: finalize now; Sarvam: its own VAD finalizes)
                nonlocal stream_open
                if stream_open:
                    stream_open = False
                    self.speech_end_t = time.perf_counter()
                    await stt.end_utterance()
                    if "live_gated" in self.compare:
                        self.compare["live_gated"].end_stream()

            try:
                while True:
                    msg = await self.ws.receive()
                    if msg["type"] == "websocket.disconnect":
                        break
                    if msg.get("bytes") is not None:
                        pcm = msg["bytes"]
                        if muted:
                            continue
                        if not server_gate:
                            await to_gated(pcm)
                            continue
                        if "live_full" in self.compare:
                            self.compare["live_full"].send_audio(pcm)
                        if gate_open:
                            await to_gated(pcm)
                        else:
                            pre_roll.append(pcm)
                    elif msg.get("text"):
                        data = json.loads(msg["text"])
                        cmd = data.get("type")
                        if cmd == "compare":
                            server_gate = True
                            await self._start_compare()
                        elif cmd == "listen":
                            self.listen = data.get("pipeline", "ours")
                        elif cmd == "speech_start":
                            self.segments += 1
                            self.speech_end_t = None
                            if not muted:
                                await stt.start_utterance()
                            if server_gate:
                                gate_open = True
                                while pre_roll:
                                    await to_gated(pre_roll.popleft())
                        elif cmd == "speech_end":
                            now = time.perf_counter()
                            self.voice_ends.append(now - data.get("silent_ms", 0) / 1000)
                            gate_open = False
                            await end_stream()
                        elif cmd == "mute" and not muted:
                            muted = True
                            gate_open = False
                            await end_stream()
                        elif cmd == "unmute":
                            muted = False
            except WebSocketDisconnect:
                pass
            finally:
                stt_task.cancel()
                warm.cancel()
                await self._cancel_turn()
                self._log_session()
                for c in self.compare.values():
                    await c.close()
                if self.tts_pool:
                    await self.tts_pool.close()

    async def _start_compare(self):
        """Comparison page asked for it: start the Live pipelines enabled in .env."""
        enabled = [n for n, on in (("live_full", COMPARE_LIVE_FULL), ("live_gated", COMPARE_LIVE_GATED)) if on]
        for name in enabled:
            self.compare[name] = LiveCompare(name, self.session_id, self.send_json, self.voice_end_before,
                                             self.send_audio, lambda n=name: self.listen == n)
        await self.send_json({"type": "compare_info", "pipelines": enabled})

    async def _warmup(self):
        """Tiny LLM + TTS calls at session start so the first real turn skips connection setup."""
        t0 = time.perf_counter()
        llm_u, tts_u = {}, {}
        try:
            await asyncio.gather(llm_warmup(llm_u, self.stack), tts_warmup(tts_u, self.stack))
            llm_inr = cost_inr(self.stack.llm_model, llm_u)
            tts_inr = cost_inr(self.stack.tts_model, tts_u)
            ms = int((time.perf_counter() - t0) * 1000)
            log.info("[timing] warm-up done in %d ms", ms)
            write_log({"type": "warmup", "session": self.session_id, "ms": {"total": ms},
                       "tokens": {"llm": llm_u, "tts": tts_u},
                       "cost_inr": {"llm": llm_inr, "tts": tts_inr, "total": round(llm_inr + tts_inr, 5)}},
                      self.log_name)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("warm-up failed (ignored)")

    def _log_session(self):
        audio_min = self.audio_bytes / (STT_SAMPLE_RATE * 2) / 60
        stt_inr = cost_inr_minutes(self.stack.stt_model, audio_min)
        turns_inr = sum(r["cost_inr"]["total"] for r in self.turn_records)
        firsts = [r["ms"]["first_audio"] for r in self.turn_records if r["ms"].get("first_audio")]
        duration_s = time.perf_counter() - self.started
        write_log({
            "type": "live_session",
            "session": self.session_id,
            "duration_s": round(duration_s, 1),
            "turns": len(self.turn_records),
            "models": {"stt": self.stack.stt_model, "llm": self.stack.llm_model, "tts": self.stack.tts_model,
                       "voice": self.stack.tts_voice},
            "stt": {"provider": self.stack.stt_provider, "audio_min": round(audio_min, 3), "usage_reported": self.stt_usage_raw,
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
        }, self.log_name)

    async def _stt_loop(self, stt):
        last_interim = None
        try:
            async for kind, stt_text in stt.events():
                self.stt_usage_raw = stt.usage or self.stt_usage_raw
                if kind == "interim":
                    last_interim = time.perf_counter()
                    await self._barge_in()
                    await self.send_json({"type": "interim", "text": stt_text})
                elif kind == "final":
                    t_final = time.perf_counter()
                    # how long STT took to finalize after the last word was seen
                    stt_ms = int((t_final - last_interim) * 1000) if last_interim else None
                    if stt_ms is not None:
                        log.info("[timing] stt finalize: %d ms after last interim", stt_ms)
                    t_end, self.speech_end_t = self.speech_end_t, None
                    if t_end:
                        log.info("[timing] stt final: %d ms after client speech_end",
                                 (t_final - t_end) * 1000)
                    last_interim = None
                    text = stt_text.strip()
                    await self._barge_in()
                    await self.send_json({"type": "final", "text": text})
                    # t0 = when the user stopped (client speech_end), else the final itself
                    t0 = t_end or t_final
                    timing = {"stt_finalize": stt_ms, "stt_final": int((t_final - t0) * 1000)}
                    meta = {"t0": "speech_end" if t_end else "final"}
                    self.turn = asyncio.create_task(self._respond(text, t0, timing, meta))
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
    async def _respond(self, text: str, t0: float, timing: dict, meta: dict):
        self.history.append(user_step(text))
        self.turn_no += 1
        turn_no = self.turn_no
        reply = ""
        tts_jobs: asyncio.Queue = asyncio.Queue()
        all_jobs: list[asyncio.Task] = []
        ms = lambda: int((time.perf_counter() - t0) * 1000)
        llm_usage: dict = {}
        tts_usages: list[dict] = []
        status = "ok"

        tts_turn = new_tts_turn(self.stack, self.tts_pool)

        def start_tts(sentence: str):
            # Synthesis starts right away (Gemini: one parallel call per sentence; Sarvam: same
            # socket, in order); playback is always in sentence order.
            n = len(tts_usages) + 1  # chunk index
            log.info("[timing] %5d ms  tts #%d sent: %r", ms(), n, sentence)
            timing.setdefault("tts_first_sent", ms())
            u: dict = {}
            tts_usages.append(u)
            q = tts_turn.say(sentence, u, on_first=lambda: log.info("[timing] %5d ms  tts #%d first audio", ms(), n))
            tts_jobs.put_nowait(q)

        async def player():
            first = True
            while (q := await tts_jobs.get()) is not None:
                while (chunk := await q.get()) is not None:
                    if first:
                        timing["first_audio"] = ms()
                        log.info("[timing] %5d ms  FIRST AUDIO SENT TO BROWSER", timing["first_audio"])
                        first = False
                    if self.listen == "ours":  # comparison page may be listening to a Live column
                        await self.send_audio(chunk)

        play_task = asyncio.create_task(player())
        all_jobs.append(play_task)
        try:
            await self.send_json({"type": "bot_start"})
            buf = ""
            first_sent = False
            async for delta in stream_reply(self.history, LIVE_SYSTEM, llm_usage, self.stack):
                if not reply:
                    timing["llm_first_token"] = ms()
                    log.info("[timing] %5d ms  llm first token", timing["llm_first_token"])
                reply += delta
                # browser buffers this and reveals it once the voice starts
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
            await tts_turn.close()
            if reply:
                self.history.append(model_step(reply))
            self._log_turn(turn_no, text, reply, status, timing, meta, llm_usage, tts_usages, t0)

    def _log_turn(self, turn_no, text, reply, status, timing, meta, llm_usage, tts_usages, t0):
        # same reference as the Live comparison: from when the user stopped speaking (client VAD)
        if timing.get("first_audio") is not None:
            t_audio = t0 + timing["first_audio"] / 1000
            voice_end = self.voice_end_before(t_audio)
            if voice_end:
                timing["first_audio_from_voice_end"] = int((t_audio - voice_end) * 1000)
        # interrupted calls may never report usage -> counted as {} (unknown)
        tts_usage = reduce(add_usage, tts_usages, {})
        llm_inr = cost_inr(self.stack.llm_model, llm_usage)
        tts_inr = cost_inr(self.stack.tts_model, tts_usage)
        record = {
            "type": "live_turn",
            "session": self.session_id,
            "turn": turn_no,
            "status": status,
            "user_text": text,
            "reply_text": reply,
            # ms are measured from meta.t0: "speech_end" (client VAD) or "final" transcript
            "meta": meta,
            "ms": timing,
            "tokens": {"llm": llm_usage, "tts": tts_usage},
            "tts_calls": len(tts_usages),
            "cost_inr": {"llm": llm_inr, "tts": tts_inr, "total": round(llm_inr + tts_inr, 5)},
        }
        self.turn_records.append(record)
        write_log(record, self.log_name)
        # per-turn stats for the comparison page (STT so far = audio minutes sent until now)
        stt_inr = cost_inr_minutes(self.stack.stt_model, self.audio_bytes / (STT_SAMPLE_RATE * 2) / 60)
        asyncio.create_task(self._safe_send({
            "type": "turn_stats", "pipeline": "ours", "status": status,
            "first_audio_ms": timing.get("first_audio_from_voice_end"),
            "inr": record["cost_inr"]["total"], "stt_inr_so_far": round(stt_inr, 5)}))


async def handle_live(ws: WebSocket):
    await ws.accept()
    try:
        await LiveSession(ws, stack_from(ws.query_params)).run()
    except Exception as e:
        log.exception("live session failed")
        with contextlib.suppress(Exception):
            await ws.send_text(json.dumps({"type": "error", "message": str(e)}))
            await ws.close()

import asyncio
import base64
import contextlib
import io
import json
import logging
import wave

import websockets
from google.genai import types

from config import DEFAULT_STACK, SARVAM_API_KEY, TTS_SAMPLE_RATE, Stack, client
from usage import usage_of_gc

log = logging.getLogger("tts")

# ---------- Gemini (gemini-3.8-flash-lite-tts) ----------
# generate_content_stream: ~0.95 s first audio vs ~4.6 s on the Interactions API (see docs, Change 5)
def _gemini_config(voice: str):
    return types.GenerateContentConfig(
        response_modalities=["AUDIO"],
        speech_config=types.SpeechConfig(voice_config=types.VoiceConfig(
            prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice))),
    )


async def _gemini_speech(text: str, usage: dict | None, stack: Stack):
    async for r in await client.aio.models.generate_content_stream(
            model=stack.tts_model, contents=text, config=_gemini_config(stack.tts_voice)):
        if usage is not None and r.usage_metadata:
            usage.update(usage_of_gc(r.usage_metadata))
        cand = r.candidates[0] if r.candidates else None
        for part in (cand.content.parts if cand and cand.content and cand.content.parts else []):
            if part.inline_data and part.inline_data.data:
                mime = part.inline_data.mime_type or ""
                if "rate=" in mime and f"rate={TTS_SAMPLE_RATE}" not in mime:
                    log.warning("unexpected TTS audio format: %s", mime)
                yield part.inline_data.data


# ---------- Sarvam (bulbul:v4-flash over WebSocket) ----------
SARVAM_TTS_URI = "wss://api.sarvam.ai/text-to-speech/ws?model={model}&send_completion_event=true"

# reply text script -> Sarvam language code (sets number / entity reading rules)
_SCRIPTS = [((0x0B80, 0x0BFF), "ta-IN"), ((0x0900, 0x097F), "hi-IN"), ((0x0C00, 0x0C7F), "te-IN"),
            ((0x0C80, 0x0CFF), "kn-IN"), ((0x0D00, 0x0D7F), "ml-IN"), ((0x0980, 0x09FF), "bn-IN"),
            ((0x0A80, 0x0AFF), "gu-IN"), ((0x0A00, 0x0A7F), "pa-IN"), ((0x0B00, 0x0B7F), "od-IN")]


def detect_lang(text: str) -> str:
    counts: dict[str, int] = {}
    for ch in text:
        o = ord(ch)
        for (a, b), code in _SCRIPTS:
            if a <= o <= b:
                counts[code] = counts.get(code, 0) + 1
    return max(counts, key=counts.get) if counts else "en-IN"


async def _sarvam_connect(model: str):
    return await websockets.connect(SARVAM_TTS_URI.format(model=model), additional_headers={"Api-Subscription-Key": SARVAM_API_KEY},
                                    max_size=None)


async def _sarvam_config(ws, text: str, stack: Stack):
    await ws.send(json.dumps({"type": "config", "data": {
        "model": stack.tts_model,
        "target_language_code": detect_lang(text),
        "speaker": stack.tts_voice,
        "pace": 1,
        "speech_sample_rate": str(TTS_SAMPLE_RATE),
        "output_audio_codec": "linear16",  # raw PCM16 mono 24 kHz, same as our player
    }}))


class SarvamPool:
    """Keeps one connected Sarvam TTS socket ready (connecting takes ~0.5-0.7 s), so a reply never
    waits for the handshake. Each reply takes the ready socket and a replacement starts at once."""

    def __init__(self, model: str):
        self.model = model
        self._next: asyncio.Task | None = None
        self._ping: asyncio.Task | None = None

    def start(self):
        self._next = asyncio.create_task(_sarvam_connect(self.model))
        self._ping = asyncio.create_task(self._keepalive())

    async def _keepalive(self):
        while True:  # idle sockets get closed by the server
            await asyncio.sleep(10)
            if self._next and self._next.done() and not self._next.exception():
                with contextlib.suppress(Exception):
                    await self._next.result().send(json.dumps({"type": "ping"}))

    async def take(self):
        task, self._next = self._next, asyncio.create_task(_sarvam_connect(self.model))
        try:
            ws = await task if task else await _sarvam_connect(self.model)
            if ws.state.name != "OPEN":
                raise ConnectionError("stale socket")
            return ws
        except Exception:
            return await _sarvam_connect(self.model)

    async def close(self):
        for t in (self._ping, self._next):
            if t:
                t.cancel()
        if self._next and self._next.done() and not self._next.cancelled() and not self._next.exception():
            with contextlib.suppress(Exception):
                await self._next.result().close()


# ---------- one reply's TTS: say(sentence) -> queue of PCM chunks (None = end), played in order ----------
class GeminiTTSTurn:
    """One Gemini call per sentence, all in parallel (played in order by the caller)."""

    def __init__(self, stack: Stack):
        self.stack = stack
        self.tasks: list[asyncio.Task] = []

    def say(self, sentence: str, usage: dict, on_first=None) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue()

        async def fill():
            first = True
            try:
                async for chunk in _gemini_speech(sentence, usage, self.stack):
                    if first and on_first:
                        on_first()
                    first = False
                    q.put_nowait(chunk)
            except Exception:
                log.exception("TTS failed for: %s", sentence)
            finally:
                q.put_nowait(None)

        self.tasks.append(asyncio.create_task(fill()))
        return q

    async def close(self):
        for t in self.tasks:
            t.cancel()


class SarvamTTSTurn:
    """All sentences of one reply on one (pre-opened) socket: config once, then text + flush per
    sentence. Sarvam answers in order, one completion event per flush."""

    def __init__(self, pool: SarvamPool, stack: Stack):
        self.pool = pool
        self.stack = stack
        self.ws = None
        self.queues: list[asyncio.Queue] = []
        self.firsts: list = []
        self.lock = asyncio.Lock()
        self.reader: asyncio.Task | None = None

    def say(self, sentence: str, usage: dict, on_first=None) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue()
        self.queues.append(q)
        self.firsts.append(on_first)
        usage["chars"] = usage.get("chars", 0) + len(sentence)  # Sarvam bills per character
        asyncio.create_task(self._send(sentence))
        return q

    async def _send(self, sentence: str):
        async with self.lock:  # keeps text/flush order = sentence order
            try:
                if self.ws is None:
                    self.ws = await self.pool.take()
                    await _sarvam_config(self.ws, sentence, self.stack)
                    self.reader = asyncio.create_task(self._read())
                await self.ws.send(json.dumps({"type": "text", "data": {"text": sentence}}))
                await self.ws.send(json.dumps({"type": "flush"}))
            except Exception:
                log.exception("Sarvam TTS send failed")
                self._fail()

    async def _read(self):
        i = 0  # index of the sentence currently being received
        got_audio = False
        try:
            async for raw in self.ws:
                m = json.loads(raw)
                if m["type"] == "audio" and i < len(self.queues):
                    if not got_audio and self.firsts[i]:
                        self.firsts[i]()
                    got_audio = True
                    self.queues[i].put_nowait(base64.b64decode(m["data"]["audio"]))
                elif m["type"] == "event" and m["data"].get("event_type") == "final":
                    if i < len(self.queues):
                        self.queues[i].put_nowait(None)
                    i += 1
                    got_audio = False
                elif m["type"] == "error":
                    log.error("Sarvam TTS error: %s", m.get("data"))
        except Exception:
            log.exception("Sarvam TTS read failed")
        finally:
            self._fail()

    def _fail(self):
        for q in self.queues:  # unblock the player
            q.put_nowait(None)

    async def close(self):
        if self.reader:
            self.reader.cancel()
        if self.ws:
            with contextlib.suppress(Exception):
                await self.ws.close()


def new_tts_turn(stack: Stack, pool: SarvamPool | None):
    return SarvamTTSTurn(pool, stack) if stack.tts_provider == "sarvam" else GeminiTTSTurn(stack)


# ---------- one-shot helpers (speaker icon in normal chat, warm-up) ----------
async def stream_speech(text: str, usage: dict | None = None, stack: Stack = DEFAULT_STACK):
    """Yield raw PCM16 mono 24 kHz chunks for `text` (one-shot)."""
    if stack.tts_provider != "sarvam":
        async for chunk in _gemini_speech(text, usage, stack):
            yield chunk
        return
    if usage is not None:
        usage["chars"] = usage.get("chars", 0) + len(text)
    ws = await _sarvam_connect(stack.tts_model)
    try:
        await _sarvam_config(ws, text, stack)
        await ws.send(json.dumps({"type": "text", "data": {"text": text}}))
        await ws.send(json.dumps({"type": "flush"}))
        async for raw in ws:
            m = json.loads(raw)
            if m["type"] == "audio":
                yield base64.b64decode(m["data"]["audio"])
            elif m["type"] == "event" and m["data"].get("event_type") == "final":
                break
            elif m["type"] == "error":
                raise RuntimeError(f"Sarvam TTS: {m.get('data')}")
    finally:
        await ws.close()


async def warmup(usage: dict | None = None, stack: Stack = DEFAULT_STACK):
    """Gemini: tiny synthesis so the connection is open. Sarvam: the session's SarvamPool pre-connects."""
    if stack.tts_provider == "sarvam":
        return
    async for _ in _gemini_speech("Hi.", usage, stack):
        pass


async def speech_wav(text: str, usage: dict | None = None, stack: Stack = DEFAULT_STACK) -> bytes:
    """Whole reply as a WAV file (speaker icon in normal chat)."""
    pcm = b"".join([chunk async for chunk in stream_speech(text, usage, stack)])
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(TTS_SAMPLE_RATE)
        w.writeframes(pcm)
    return buf.getvalue()

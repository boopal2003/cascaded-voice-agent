import asyncio
import base64
import contextlib
import logging

from google.genai import types

import json

from config import (DEFAULT_STACK, SARVAM_API_KEY, SARVAM_KEYTERMS, SARVAM_STT_MODE, STT_MODEL,
                    STT_SAMPLE_RATE, Stack, client)
from usage import usage_of_gc

log = logging.getLogger("stt")


async def transcribe_clip(audio: bytes, mime_type: str, usage: dict | None = None) -> str:
    """Mic button: transcribe a whole recorded clip (non-streaming).
    Uses generate_content (the Interactions API added ~4 s per call, see docs, Change 5)."""
    mime_type = mime_type.split(";")[0] or "audio/webm"  # drop ";codecs=opus"
    r = await client.aio.models.generate_content(
        model=STT_MODEL,
        contents=[types.Part.from_bytes(data=audio, mime_type=mime_type)],
    )
    if usage is not None:
        usage.update(usage_of_gc(r.usage_metadata))
    # transcribe models return the text in audio_transcription parts, not text parts
    parts = r.candidates[0].content.parts if r.candidates and r.candidates[0].content else []
    text = " ".join(p.audio_transcription.text for p in parts or []
                    if p.audio_transcription and p.audio_transcription.text)
    return text.strip()


# ---------- live STT: same interface for every provider ----------
#   async with live_connect() as stt:
#       await stt.start_utterance()          # client VAD says the user started
#       await stt.send_audio(pcm16_16k)      # gated mic audio
#       await stt.end_utterance()            # client VAD says the user stopped
#       async for kind, text in stt.events(): # ("interim" | "final", text)
#   stt.usage -> raw provider usage info (logged with the session)

class GeminiLiveSTT:
    """gemini-3.5-transcribe-live over the Live API (server VAD + audio_stream_end)."""

    def __init__(self, session):
        self.s = session
        self.usage: dict | None = None

    async def start_utterance(self):
        pass  # Gemini's server VAD detects the start itself

    async def send_audio(self, pcm: bytes):
        await self.s.send_realtime_input(audio=types.Blob(data=pcm, mime_type=f"audio/pcm;rate={STT_SAMPLE_RATE}"))

    async def end_utterance(self):
        # finalizes the turn immediately (hybrid VAD)
        await self.s.send_realtime_input(audio_stream_end=True)

    async def events(self):
        while True:
            async for r in self.s.receive():
                if r.usage_metadata:
                    self.usage = r.usage_metadata.model_dump(exclude_none=True, mode="json")
                sc = r.server_content
                if not sc:
                    continue
                if sc.interim_input_transcription and (sc.interim_input_transcription.text or "").strip():
                    yield "interim", sc.interim_input_transcription.text
                if sc.input_transcription and (sc.input_transcription.text or "").strip():
                    yield "final", sc.input_transcription.text


class SarvamRealtimeSTT:
    """Sarvam realtime STT (stream_type=fast) with MANUAL endpointing: our client VAD gate decides
    turn boundaries (speech_start / speech_end), so Sarvam finalizes exactly when our gate closes.
    (Sarvam's own VAD at 600 ms split sentences on short pauses, see approach-2 doc.)"""

    def __init__(self, ws):
        self.ws = ws
        self.usage: dict | None = None
        self._ping = asyncio.create_task(self._keepalive())

    async def _keepalive(self):
        # no audio is sent while the user is silent (gate closed) -> avoid the 1008 inactivity close
        from sarvamai import RealtimePing
        while True:
            await asyncio.sleep(10)
            with contextlib.suppress(Exception):
                await self.ws.send_realtime_ping(RealtimePing())

    async def send_audio(self, pcm: bytes):
        from sarvamai import RealtimeAudioInput
        await self.ws.send_realtime_audio_input(RealtimeAudioInput(audio=base64.b64encode(pcm).decode()))

    async def start_utterance(self):
        from sarvamai import RealtimeSpeechStart
        await self.ws.send_realtime_speech_start(RealtimeSpeechStart())

    async def end_utterance(self):
        from sarvamai import RealtimeSpeechEnd
        await self.ws.send_realtime_speech_end(RealtimeSpeechEnd())

    async def events(self):
        async for m in self.ws:
            ev = getattr(m, "event", None)
            if ev == "transcript.partial" and (m.text or "").strip():
                yield "interim", m.text
            elif ev == "transcript.final":
                if (m.text or "").strip():
                    yield "final", m.text
            elif ev == "session.end":
                self.usage = m.model_dump(exclude_none=True, mode="json")
            elif ev == "error":
                log.error("sarvam error %s: %s (fatal=%s)", m.code, m.message, m.is_fatal)
                if m.is_fatal:
                    raise RuntimeError(f"Sarvam STT: {m.message}")

    def close(self):
        self._ping.cancel()


@contextlib.asynccontextmanager
async def live_connect(stack: Stack = DEFAULT_STACK):
    """Live mode STT session for the stack's STT provider (gemini | sarvam)."""
    if stack.stt_provider == "sarvam":
        from sarvamai import AsyncSarvamAI
        sarvam = AsyncSarvamAI(api_subscription_key=SARVAM_API_KEY)
        extra = {"keyterms": json.dumps(SARVAM_KEYTERMS)} if stack.stt_model == "saaras:v4" and SARVAM_KEYTERMS else {}
        async with sarvam.speech_to_text_realtime_streaming.connect(
            model=stack.stt_model,
            language_code="auto",
            mode=SARVAM_STT_MODE,
            stream_type="fast",
            endpointing="manual",
            sample_rate=str(STT_SAMPLE_RATE),
            **extra,
        ) as ws:
            stt = SarvamRealtimeSTT(ws)
            try:
                yield stt
            finally:
                stt.close()
    else:
        config = types.LiveConnectConfig(
            response_modalities=["TEXT"],
            input_audio_transcription=types.AudioTranscriptionConfig(language_codes=[]),
        )
        async with client.aio.live.connect(model=stack.stt_model, config=config) as session:
            yield GeminiLiveSTT(session)

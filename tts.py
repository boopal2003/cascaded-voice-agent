import io
import logging
import wave

from google.genai import types

from config import TTS_MODEL, TTS_SAMPLE_RATE, TTS_VOICE, client
from usage import usage_of_gc

log = logging.getLogger("tts")

# generate_content_stream: ~0.95 s first audio vs ~4.6 s on the Interactions API (see docs, Change 5)
_CONFIG = types.GenerateContentConfig(
    response_modalities=["AUDIO"],
    speech_config=types.SpeechConfig(voice_config=types.VoiceConfig(
        prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=TTS_VOICE))),
)


async def stream_speech(text: str, usage: dict | None = None):
    """Yield raw PCM16 mono 24 kHz chunks as they are synthesized.
    If `usage` is given it is filled with token counts from the stream's usage_metadata."""
    async for r in await client.aio.models.generate_content_stream(
            model=TTS_MODEL, contents=text, config=_CONFIG):
        if usage is not None and r.usage_metadata:
            usage.update(usage_of_gc(r.usage_metadata))
        cand = r.candidates[0] if r.candidates else None
        for part in (cand.content.parts if cand and cand.content and cand.content.parts else []):
            if part.inline_data and part.inline_data.data:
                mime = part.inline_data.mime_type or ""
                if "rate=" in mime and f"rate={TTS_SAMPLE_RATE}" not in mime:
                    log.warning("unexpected TTS audio format: %s", mime)
                yield part.inline_data.data


async def warmup(usage: dict | None = None):
    """Tiny synthesis so the TTS connection is open before the first real turn."""
    async for _ in stream_speech("Hi.", usage):
        pass


async def speech_wav(text: str, usage: dict | None = None) -> bytes:
    """Whole reply as a WAV file (speaker icon in normal chat)."""
    pcm = b"".join([chunk async for chunk in stream_speech(text, usage)])
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(TTS_SAMPLE_RATE)
        w.writeframes(pcm)
    return buf.getvalue()

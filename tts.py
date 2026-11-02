import base64
import io
import wave

from config import TTS_MODEL, TTS_SAMPLE_RATE, TTS_VOICE, client
from usage import usage_of


async def stream_speech(text: str, usage: dict | None = None):
    """Yield raw PCM16 mono 24 kHz chunks as they are synthesized.
    If `usage` is given it is filled with token counts when the stream completes."""
    stream = await client.aio.interactions.create(
        model=TTS_MODEL,
        input=[{"type": "user_input", "content": [{"type": "text", "text": text}]}],
        response_format={"type": "audio", "mime_type": "audio/l16", "sample_rate": TTS_SAMPLE_RATE},
        generation_config={"speech_config": [{"voice": TTS_VOICE}]},
        stream=True,
    )
    async for event in stream:
        if event.event_type == "step.delta" and event.delta.type == "audio" and event.delta.data:
            yield base64.b64decode(event.delta.data)
        elif event.event_type == "interaction.completed" and usage is not None:
            usage.update(usage_of(event.interaction.usage))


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

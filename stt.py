from google.genai import types

from config import STT_LIVE_MODEL, STT_MODEL, client
from usage import usage_of_gc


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


def live_connect():
    """Live mode: open a streaming transcription session (server-side VAD)."""
    config = types.LiveConnectConfig(
        response_modalities=["TEXT"],
        input_audio_transcription=types.AudioTranscriptionConfig(language_codes=[]),
    )
    return client.aio.live.connect(model=STT_LIVE_MODEL, config=config)

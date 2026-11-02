import base64

from google.genai import types

from config import STT_LIVE_MODEL, STT_MODEL, client
from usage import usage_of


async def transcribe_clip(audio: bytes, mime_type: str, usage: dict | None = None) -> str:
    """Mic button: transcribe a whole recorded clip (non-streaming)."""
    mime_type = mime_type.split(";")[0] or "audio/webm"  # drop ";codecs=opus"
    interaction = await client.aio.interactions.create(
        model=STT_MODEL,
        input=[{
            "type": "audio",
            "data": base64.b64encode(audio).decode(),
            "mime_type": mime_type,
        }],
    )
    if usage is not None:
        usage.update(usage_of(interaction.usage))
    return (interaction.output_text or "").strip()


def live_connect():
    """Live mode: open a streaming transcription session (server-side VAD)."""
    config = types.LiveConnectConfig(
        response_modalities=["TEXT"],
        input_audio_transcription=types.AudioTranscriptionConfig(language_codes=[]),
    )
    return client.aio.live.connect(model=STT_LIVE_MODEL, config=config)

from google.genai import types

from config import LLM_MODEL, client
from usage import usage_of_gc

# generate_content_stream: ~1.2 s first token vs ~5 s on the Interactions API (see docs, Change 5)


def user_step(text: str) -> dict:
    return {"role": "user", "parts": [{"text": text}]}


def model_step(text: str) -> dict:
    return {"role": "model", "parts": [{"text": text}]}


async def warmup(usage: dict | None = None):
    """1-token call so the HTTP connection is open before the first real turn."""
    r = await client.aio.models.generate_content(
        model=LLM_MODEL, contents="hi",
        config=types.GenerateContentConfig(
            max_output_tokens=1, thinking_config=types.ThinkingConfig(thinking_level="MINIMAL")))
    if usage is not None:
        usage.update(usage_of_gc(r.usage_metadata))


async def stream_reply(history: list[dict], system: str, usage: dict | None = None):
    """Yield text deltas from flash-lite with minimal thinking.
    If `usage` is given it is filled with token counts from the stream's usage_metadata."""
    config = types.GenerateContentConfig(
        system_instruction=system,
        thinking_config=types.ThinkingConfig(thinking_level="MINIMAL"),
    )
    async for r in await client.aio.models.generate_content_stream(
            model=LLM_MODEL, contents=history, config=config):
        if usage is not None and r.usage_metadata:
            usage.update(usage_of_gc(r.usage_metadata))  # cumulative, last one wins
        if r.text:
            yield r.text

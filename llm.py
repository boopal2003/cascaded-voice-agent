from config import LLM_MODEL, client
from usage import usage_of


def user_step(text: str) -> dict:
    return {"type": "user_input", "content": [{"type": "text", "text": text}]}


def model_step(text: str) -> dict:
    return {"type": "model_output", "content": [{"type": "text", "text": text}]}


async def stream_reply(history: list[dict], system: str, usage: dict | None = None):
    """Yield text deltas from flash-lite with minimal thinking.
    If `usage` is given it is filled with token counts when the stream completes."""
    stream = await client.aio.interactions.create(
        model=LLM_MODEL,
        input=history,
        system_instruction=system,
        generation_config={"thinking_level": "minimal"},
        stream=True,
    )
    async for event in stream:
        if event.event_type == "step.delta" and event.delta.type == "text":
            if event.delta.text:
                yield event.delta.text
        elif event.event_type == "interaction.completed" and usage is not None:
            usage.update(usage_of(event.interaction.usage))

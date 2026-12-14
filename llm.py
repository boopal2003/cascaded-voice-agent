import json

import httpx
from google.genai import types

from config import DEFAULT_STACK, LLM_API_BASES, Stack, api_key, client
from usage import usage_of_gc

# Gemini: generate_content_stream: ~1.2 s first token vs ~5 s on the Interactions API (see docs, Change 5)
# Groq / Cerebras: OpenAI-compatible /chat/completions over one kept-alive HTTP connection (approach 4)

# History is kept in Gemini's format ({"role": "user"|"model", "parts": [{"text"}]}) for every provider.


def user_step(text: str) -> dict:
    return {"role": "user", "parts": [{"text": text}]}


def model_step(text: str) -> dict:
    return {"role": "model", "parts": [{"text": text}]}


_http: dict[str, httpx.AsyncClient] = {}  # one kept-alive connection per provider


def _client(provider: str) -> httpx.AsyncClient:
    if provider not in _http:
        _http[provider] = httpx.AsyncClient(base_url=LLM_API_BASES[provider], timeout=30,
                                            headers={"Authorization": f"Bearer {api_key(provider)}"})
    return _http[provider]


def _openai_messages(history: list[dict], system: str) -> list[dict]:
    msgs = [{"role": "system", "content": system}]
    for step in history:
        msgs.append({"role": "assistant" if step["role"] == "model" else "user",
                     "content": "".join(p.get("text", "") for p in step["parts"])})
    return msgs


def _usage_of_openai(u: dict) -> dict:
    """OpenAI-style usage -> {in, out, total}. Reasoning tokens are already inside completion_tokens."""
    return {"in": u.get("prompt_tokens") or 0, "out": u.get("completion_tokens") or 0,
            "total": u.get("total_tokens") or 0}


async def warmup(usage: dict | None = None, stack: Stack = DEFAULT_STACK):
    """Open the HTTP connection before the first real turn.
    Gemini: 1-token call. Groq / Cerebras: free GET /models (no tokens)."""
    if stack.llm_provider != "gemini":
        await _client(stack.llm_provider).get("/models")
        return
    r = await client.aio.models.generate_content(
        model=stack.llm_model, contents="hi",
        config=types.GenerateContentConfig(
            max_output_tokens=1, thinking_config=types.ThinkingConfig(thinking_level="MINIMAL")))
    if usage is not None:
        usage.update(usage_of_gc(r.usage_metadata))


async def _openai_stream(history: list[dict], system: str, usage: dict | None, stack: Stack):
    body = {"model": stack.llm_model, "messages": _openai_messages(history, system), "stream": True,
            "stream_options": {"include_usage": True}}
    if stack.llm_reasoning:
        body["reasoning_effort"] = stack.llm_reasoning  # "none" = no thinking (Qwen), "low" for gpt-oss
    async with _client(stack.llm_provider).stream("POST", "/chat/completions", json=body) as r:
        if r.status_code != 200:
            raise RuntimeError(f"{stack.llm_provider} {r.status_code}: {(await r.aread())[:300]!r}")
        async for line in r.aiter_lines():
            if not line.startswith("data: ") or line == "data: [DONE]":
                continue
            d = json.loads(line[6:])
            u = d.get("usage") or (d.get("x_groq") or {}).get("usage")
            if usage is not None and u:
                usage.update(_usage_of_openai(u))
            for ch in d.get("choices") or []:
                text = (ch.get("delta") or {}).get("content")
                if text:
                    yield text


async def stream_reply(history: list[dict], system: str, usage: dict | None = None,
                       stack: Stack = DEFAULT_STACK):
    """Yield text deltas from the stack's LLM, with thinking off / minimal.
    If `usage` is given it is filled with token counts."""
    if stack.llm_provider != "gemini":
        async for text in _openai_stream(history, system, usage, stack):
            yield text
        return
    config = types.GenerateContentConfig(
        system_instruction=system,
        thinking_config=types.ThinkingConfig(thinking_level="MINIMAL"),
    )
    async for r in await client.aio.models.generate_content_stream(
            model=stack.llm_model, contents=history, config=config):
        if usage is not None and r.usage_metadata:
            usage.update(usage_of_gc(r.usage_metadata))  # cumulative, last one wins
        if r.text:
            yield r.text

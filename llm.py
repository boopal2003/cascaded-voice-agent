import json

import httpx
from google.genai import types

from config import LLM_API_BASE, LLM_API_KEY, LLM_MODEL, LLM_PROVIDER, LLM_REASONING_EFFORT, client
from usage import usage_of_gc

# Gemini: generate_content_stream: ~1.2 s first token vs ~5 s on the Interactions API (see docs, Change 5)
# Groq / Cerebras: OpenAI-compatible /chat/completions over one kept-alive HTTP connection (approach 4)

# History is kept in Gemini's format ({"role": "user"|"model", "parts": [{"text"}]}) for every provider.


def user_step(text: str) -> dict:
    return {"role": "user", "parts": [{"text": text}]}


def model_step(text: str) -> dict:
    return {"role": "model", "parts": [{"text": text}]}


_http: httpx.AsyncClient | None = None


def _client() -> httpx.AsyncClient:
    global _http
    if _http is None:
        _http = httpx.AsyncClient(base_url=LLM_API_BASE, timeout=30,
                                  headers={"Authorization": f"Bearer {LLM_API_KEY}"})
    return _http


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


async def warmup(usage: dict | None = None):
    """Open the HTTP connection before the first real turn.
    Gemini: 1-token call. Groq / Cerebras: free GET /models (no tokens)."""
    if LLM_PROVIDER != "gemini":
        await _client().get("/models")
        return
    r = await client.aio.models.generate_content(
        model=LLM_MODEL, contents="hi",
        config=types.GenerateContentConfig(
            max_output_tokens=1, thinking_config=types.ThinkingConfig(thinking_level="MINIMAL")))
    if usage is not None:
        usage.update(usage_of_gc(r.usage_metadata))


async def _openai_stream(history: list[dict], system: str, usage: dict | None):
    body = {"model": LLM_MODEL, "messages": _openai_messages(history, system), "stream": True,
            "stream_options": {"include_usage": True}}
    if LLM_REASONING_EFFORT:
        body["reasoning_effort"] = LLM_REASONING_EFFORT  # "none" = no thinking (Qwen), "low" for gpt-oss
    async with _client().stream("POST", "/chat/completions", json=body) as r:
        if r.status_code != 200:
            raise RuntimeError(f"{LLM_PROVIDER} {r.status_code}: {(await r.aread())[:300]!r}")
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


async def stream_reply(history: list[dict], system: str, usage: dict | None = None):
    """Yield text deltas from the configured LLM (LLM_PROVIDER), with thinking off / minimal.
    If `usage` is given it is filled with token counts."""
    if LLM_PROVIDER != "gemini":
        async for text in _openai_stream(history, system, usage):
            yield text
        return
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

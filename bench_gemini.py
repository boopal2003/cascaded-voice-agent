"""Benchmark Gemini LLM + TTS latency outside the app.

Usage:  python bench_gemini.py [runs]      (default 3 runs per case)
Prints a median table and appends every run to logs/bench.log (JSON lines).
"""
import asyncio
import statistics
import sys
import time

from google.genai import types

from config import LLM_MODEL, TTS_MODEL, TTS_SAMPLE_RATE, TTS_VOICE, client
from usage import write_log

PROMPT = "What is the difference between M sand and P sand? Answer in 2 short sentences."
SYSTEM = "You are a helpful voice assistant. Reply short, plain text, no markdown."
SHORT_TEXT = "Hello there!"
LONG_TEXT = ("M sand is manufactured from crushed granite and is used for concrete, "
             "while P sand is a finer, sieved version made for smooth plastering work.")


# ---------- LLM cases: each returns (first_token_ms, total_ms, chunks) ----------
async def llm_interactions(model=LLM_MODEL, service_tier=None):
    kw = {"service_tier": service_tier} if service_tier else {}
    t0 = time.perf_counter()
    first, chunks = None, 0
    stream = await client.aio.interactions.create(
        model=model, input=PROMPT, system_instruction=SYSTEM,
        generation_config={"thinking_level": "minimal"}, stream=True, **kw)
    async for ev in stream:
        if ev.event_type == "step.delta" and ev.delta.type == "text" and ev.delta.text:
            chunks += 1
            first = first or (time.perf_counter() - t0)
    return first, time.perf_counter() - t0, chunks


async def llm_generate_content(model=LLM_MODEL, service_tier=None):
    cfg = types.GenerateContentConfig(
        system_instruction=SYSTEM,
        thinking_config=types.ThinkingConfig(thinking_level="MINIMAL"),
        **({"service_tier": service_tier} if service_tier else {}))
    t0 = time.perf_counter()
    first, chunks = None, 0
    async for r in await client.aio.models.generate_content_stream(model=model, contents=PROMPT, config=cfg):
        if r.text:
            chunks += 1
            first = first or (time.perf_counter() - t0)
    return first, time.perf_counter() - t0, chunks


# ---------- TTS cases ----------
async def tts_interactions(text, stream=True):
    t0 = time.perf_counter()
    first, chunks = None, 0
    kw = dict(
        model=TTS_MODEL,
        input=[{"type": "user_input", "content": [{"type": "text", "text": text}]}],
        response_format={"type": "audio", "mime_type": "audio/l16", "sample_rate": TTS_SAMPLE_RATE},
        generation_config={"speech_config": [{"voice": TTS_VOICE}]},
    )
    if stream:
        async for ev in await client.aio.interactions.create(stream=True, **kw):
            if ev.event_type == "step.delta" and ev.delta.type == "audio" and ev.delta.data:
                chunks += 1
                first = first or (time.perf_counter() - t0)
    else:
        await client.aio.interactions.create(**kw)
        first, chunks = time.perf_counter() - t0, 1
    return first, time.perf_counter() - t0, chunks


async def tts_generate_content(text):
    cfg = types.GenerateContentConfig(
        response_modalities=["AUDIO"],
        speech_config=types.SpeechConfig(voice_config=types.VoiceConfig(
            prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=TTS_VOICE))))
    t0 = time.perf_counter()
    first, chunks = None, 0
    async for r in await client.aio.models.generate_content_stream(model=TTS_MODEL, contents=text, config=cfg):
        parts = (r.candidates or [None])[0]
        parts = parts.content.parts if parts and parts.content else []
        if any(p.inline_data for p in parts or []):
            chunks += 1
            first = first or (time.perf_counter() - t0)
    return first, time.perf_counter() - t0, chunks


CASES = [
    ("LLM  flash-lite 3.5 | interactions (current)", lambda: llm_interactions()),
    ("LLM  flash-lite 3.5 | interactions + priority", lambda: llm_interactions(service_tier="priority")),
    ("LLM  flash-lite 3.5 | generate_content_stream", lambda: llm_generate_content()),
    ("LLM  flash-lite 3.5 | generate_content_stream + priority", lambda: llm_generate_content(service_tier="PRIORITY")),
    ("LLM  flash-lite 3.1 | interactions", lambda: llm_interactions(model="gemini-3.1-flash-lite")),
    ("LLM  flash-lite 3.1 | generate_content_stream", lambda: llm_generate_content(model="gemini-3.1-flash-lite")),
    ("TTS  short text | interactions stream (current)", lambda: tts_interactions(SHORT_TEXT)),
    ("TTS  long text  | interactions stream", lambda: tts_interactions(LONG_TEXT)),
    ("TTS  short text | interactions non-stream", lambda: tts_interactions(SHORT_TEXT, stream=False)),
    ("TTS  short text | generate_content_stream", lambda: tts_generate_content(SHORT_TEXT)),
]


async def main(runs: int):
    rows = []
    for name, fn in CASES:
        firsts, totals, err = [], [], None
        for i in range(runs):
            try:
                first, total, chunks = await fn()
                firsts.append((first or total) * 1000)
                totals.append(total * 1000)
                write_log({"type": "bench", "case": name, "run": i + 1,
                           "ms": {"first": int((first or total) * 1000), "total": int(total * 1000)},
                           "chunks": chunks})
            except Exception as e:
                err = str(e).splitlines()[0][:90]
                write_log({"type": "bench", "case": name, "run": i + 1, "error": err})
                break
        rows.append((name, firsts, totals, err))
        print(f"done: {name}", flush=True)

    print(f"\n| Case | first (median ms) | first (all runs) | total (median ms) |")
    print("|---|---|---|---|")
    for name, firsts, totals, err in rows:
        if err and not firsts:
            print(f"| {name} | error: {err} | | |")
            continue
        print(f"| {name} | {int(statistics.median(firsts))} | {', '.join(str(int(x)) for x in firsts)} "
              f"| {int(statistics.median(totals))} |")


if __name__ == "__main__":
    asyncio.run(main(int(sys.argv[1]) if len(sys.argv) > 1 else 3))

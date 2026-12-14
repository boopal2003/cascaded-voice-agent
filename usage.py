"""Token usage, cost (INR) and the JSON-lines test logs (logs/*.log, one file per pipeline)."""
import json
import os
from datetime import datetime

from config import BASE_DIR, DEFAULT_STACK, SARVAM_TTS_INR_PER_1K_CHARS, Stack

PROVIDER = "gemini"
USD_INR = float(os.getenv("USD_INR", "88"))
LOG_DIR = BASE_DIR / "logs"


def log_name(stack: Stack) -> str:
    """Our pipeline's log file, one per STT + LLM + TTS combination (approach)."""
    stt = f"sarvam-{stack.stt_model.replace(':', '-')}" if stack.stt_provider == "sarvam" else "gemini-transcribe"
    llm = "flash-lite" if stack.llm_provider == "gemini" else f"{stack.llm_provider}-{stack.llm_model.split('/')[-1]}"
    tts = f"sarvam-{stack.tts_model.replace(':', '-')}" if stack.tts_provider == "sarvam" else "flash-lite-tts"
    return f"{stt}_{llm}_{tts}.log"


LOG_FILE = LOG_DIR / log_name(DEFAULT_STACK)

# USD per 1M tokens (Standard paid tier), from ai.google.dev/gemini-api/docs/pricing (2026-11-02).
# TTS prices double from 2027-01-01 ($1.00 in / $12.00 out) -> update then.
PRICES = {
    "gemini-3.5-flash-lite": {"in": 0.30, "out": 2.50},       # out includes thinking
    "gemini-3.5-transcribe": {"in": 2.00, "out": 12.00},
    "gemini-3.8-flash-lite-tts": {"in": 0.50, "out": 6.00},
    # Groq (console.groq.com/docs/models, 2026-11-03). Our key is on the free tier -> real cost ₹0,
    # list price logged so it compares with a paid setup.
    "qwen/qwen3.8-27b": {"in": 0.80, "out": 4.00},
    "openai/gpt-oss-120b": {"in": 0.15, "out": 0.60},
    "openai/gpt-oss-20b": {"in": 0.075, "out": 0.30},
    # Cerebras pay-as-you-go (inference-docs.cerebras.ai model pages, 2026-11-03)
    "qwen-3.8-27b": {"in": 0.99, "out": 1.49},
    "gpt-oss-120b": {"in": 0.35, "out": 0.75},
}
# Native Live (comparison only), USD per 1M tokens by modality. Thinking billed as output text.
LIVE_PRICES = {
    "gemini-3.8-live": {"in_text": 0.75, "in_audio": 3.00, "out_text": 4.50, "out_audio": 12.00},
}
# Live transcription is billed per audio minute (input + output text), USD.
PRICE_PER_MIN = {
    "gemini-3.5-transcribe-live": {"in": 0.005, "out": 0.004},
}
# Sarvam bills in INR per hour of audio (per second): ₹30/hr STT (docs.sarvam.ai pricing, 2026-11-03).
# saaras:v4 assumed the same ₹30/hr (not listed separately) -> verify on the Sarvam usage page.
INR_PER_MIN = {
    "saaras:v3-realtime": 30 / 60,
    "saaras:v4": 30 / 60,
}


def usage_of(u) -> dict:
    """Interactions API Usage -> {in, out, thought, total} (None-safe)."""
    if u is None:
        return {}
    return {
        "in": u.total_input_tokens or 0,
        "out": u.total_output_tokens or 0,
        "thought": u.total_thought_tokens or 0,
        "total": u.total_tokens or 0,
    }


def usage_of_gc(u) -> dict:
    """generate_content usage_metadata -> {in, out, thought, total} (None-safe)."""
    if u is None:
        return {}
    return {
        "in": u.prompt_token_count or 0,
        "out": u.candidates_token_count or 0,
        "thought": u.thoughts_token_count or 0,
        "total": u.total_token_count or 0,
    }


def add_usage(a: dict, b: dict) -> dict:
    return {k: a.get(k, 0) + b.get(k, 0) for k in set(a) | set(b)}


def cost_inr(model: str, usage: dict) -> float:
    if model.startswith("bulbul") and usage:  # Sarvam TTS: billed per character, in INR
        return round(usage.get("chars", 0) / 1000 * SARVAM_TTS_INR_PER_1K_CHARS, 5)
    p = PRICES.get(model)
    if not p or not usage:
        return 0.0
    out = usage.get("out", 0) + usage.get("thought", 0)
    usd = (usage.get("in", 0) * p["in"] + out * p["out"]) / 1_000_000
    return round(usd * USD_INR, 5)


def cost_inr_minutes(model: str, minutes: float) -> float:
    if model in INR_PER_MIN:
        return round(minutes * INR_PER_MIN[model], 5)
    p = PRICE_PER_MIN.get(model)
    if not p:
        return 0.0
    return round(minutes * (p["in"] + p["out"]) * USD_INR, 5)


def usage_of_live(u) -> dict:
    """Live API usage_metadata (one per turn; prompt includes the re-billed conversation context)."""
    if u is None:
        return {}
    by = lambda details: {d.modality.name if hasattr(d.modality, "name") else str(d.modality): d.token_count or 0
                          for d in (details or [])}
    p, r = by(u.prompt_tokens_details), by(u.response_tokens_details)
    prompt = u.prompt_token_count or 0
    return {
        "in": prompt,
        "in_audio": p.get("AUDIO", 0),
        # prompt tokens not broken down by modality are counted as text (cheapest)
        "in_text": prompt - p.get("AUDIO", 0),
        "out": u.response_token_count or 0,
        "out_audio": r.get("AUDIO", 0),
        "out_text": (u.response_token_count or 0) - r.get("AUDIO", 0),
        "thought": u.thoughts_token_count or 0,
        "total": u.total_token_count or 0,
    }


def cost_inr_live(model: str, usage: dict) -> float:
    p = LIVE_PRICES.get(model)
    if not p or not usage:
        return 0.0
    usd = (usage.get("in_text", 0) * p["in_text"] + usage.get("in_audio", 0) * p["in_audio"]
           + (usage.get("out_text", 0) + usage.get("thought", 0)) * p["out_text"]
           + usage.get("out_audio", 0) * p["out_audio"]) / 1_000_000
    return round(usd * USD_INR, 5)


def write_log(record: dict, log_name: str | None = None):
    """Append one JSON line with date/time + provider to logs/<log_name> (default: our pipeline)."""
    path = LOG_DIR / log_name if log_name else LOG_FILE
    path.parent.mkdir(exist_ok=True)
    line = {"ts": datetime.now().isoformat(timespec="seconds"), "provider": PROVIDER,
            "usd_inr": USD_INR, **record}
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(line, ensure_ascii=False) + "\n")

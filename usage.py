"""Token usage, cost (INR) and the JSON-lines test log (logs/usage.log)."""
import json
import os
from datetime import datetime

from config import BASE_DIR

PROVIDER = "gemini"
USD_INR = float(os.getenv("USD_INR", "88"))
LOG_FILE = BASE_DIR / "logs" / "usage.log"

# USD per 1M tokens (Standard paid tier), from ai.google.dev/gemini-api/docs/pricing (2026-11-02).
# TTS prices double from 2027-01-01 ($1.00 in / $12.00 out) -> update then.
PRICES = {
    "gemini-3.5-flash-lite": {"in": 0.30, "out": 2.50},       # out includes thinking
    "gemini-3.5-transcribe": {"in": 2.00, "out": 12.00},
    "gemini-3.8-flash-lite-tts": {"in": 0.50, "out": 6.00},
}
# Live transcription is billed per audio minute (input + output text).
PRICE_PER_MIN = {
    "gemini-3.5-transcribe-live": {"in": 0.005, "out": 0.004},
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
    p = PRICES.get(model)
    if not p or not usage:
        return 0.0
    out = usage.get("out", 0) + usage.get("thought", 0)
    usd = (usage.get("in", 0) * p["in"] + out * p["out"]) / 1_000_000
    return round(usd * USD_INR, 5)


def cost_inr_minutes(model: str, minutes: float) -> float:
    p = PRICE_PER_MIN.get(model)
    if not p:
        return 0.0
    return round(minutes * (p["in"] + p["out"]) * USD_INR, 5)


def write_log(record: dict):
    """Append one JSON line with date/time + provider."""
    LOG_FILE.parent.mkdir(exist_ok=True)
    line = {"ts": datetime.now().isoformat(timespec="seconds"), "provider": PROVIDER,
            "usd_inr": USD_INR, **record}
    with LOG_FILE.open("a", encoding="utf-8") as f:
        f.write(json.dumps(line, ensure_ascii=False) + "\n")

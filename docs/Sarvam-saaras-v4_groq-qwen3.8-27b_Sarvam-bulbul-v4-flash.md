# Approach 4: Sarvam `saaras:v4` → Groq `qwen/qwen3.8-27b` (or Cerebras) → Sarvam `bulbul:v4-flash`

Approach 3 (Sarvam STT, Silero VAD gate, manual endpointing, warm-up, text synced to voice, Bulbul TTS) with **only the LLM changed**, from `gemini-3.5-flash-lite` to an open model on a fast inference provider (**Groq**, or **Cerebras** with the same switch).

## Why
- After approach 3 the **LLM was the biggest delay**: Flash-Lite first token 1.1–2.7 s, out of about 2.5–4.2 s from voice end. Goal: cut about 1 s.
- Groq and Cerebras run open models on custom chips, and their APIs are OpenAI-compatible, so no new SDK is needed (`httpx`, already installed).
- **Keys:** Groq is on the free tier (rate-limited, ₹0). Cerebras has $5 free credit, kept for the final head-to-head.

## Model choice (measured 2026-11-03, before building)
Models on our keys: Groq `openai/gpt-oss-120b`, `openai/gpt-oss-20b`, `qwen/qwen3.8-27b` (plus speech/guard models); Cerebras `gpt-oss-120b`, `qwen-3.8-27b`.

Direct streaming test with our `LIVE_SYSTEM` prompt (2 runs each, English + Tamil "M sand vs P sand" question):

| Provider · model | Setting | First token | Notes |
|---|---|---|---|
| Groq `qwen/qwen3.8-27b` | `reasoning_effort=none` | **128–534 ms** (mostly 130–180) | fastest; short replies |
| Groq `openai/gpt-oss-120b` | `reasoning_effort=low` | 544–739 ms | can't turn reasoning fully off |
| Cerebras `gpt-oss-120b` | `reasoning_effort=low` | 370–593 ms | |
| Cerebras `qwen-3.8-27b` | default (thinking **on**) | 399–2,398 ms | Tamil question: ~1,900 thinking tokens |
| Cerebras `qwen-3.8-27b` | `reasoning_effort=none` | 350–1,164 ms (mostly 350–630) | |

- **Default: Groq `qwen/qwen3.8-27b` with thinking off.** Cerebras default is `qwen-3.8-27b` (same family, same prompt behaviour).
- ⚠️ **Tamil quality** is the main risk: all four gave Tamil replies with odd words or wrong facts about M sand / P sand. To judge in the live test against approach 3.

**Prices** (USD per 1M tokens, in / out; 2026-11-03): Groq `qwen/qwen3.8-27b` 0.80 / 4.00, `gpt-oss-120b` 0.15 / 0.60, `gpt-oss-20b` 0.075 / 0.30 (console.groq.com/docs/models). Cerebras `qwen-3.8-27b` 0.99 / 1.49, `gpt-oss-120b` 0.35 / 0.75 (model pages). Flash-Lite was 0.30 / 2.50. Logs use the list price even on Groq's free tier, so numbers compare with a paid setup.

## Setup
`.env`:
```
STT_PROVIDER=sarvam
TTS_PROVIDER=sarvam
LLM_PROVIDER=groq                 # groq | cerebras | gemini (= approach 3)
GROQ_API_KEY=...
CEREBRAS_API_KEY=...
LLM_MODEL=...                     # optional; default groq qwen/qwen3.8-27b, cerebras qwen-3.8-27b
LLM_REASONING_EFFORT=...          # optional; default "none" (Qwen), "low" for gpt-oss
```
Log: `logs/sarvam-saaras-v4_groq-qwen3.8-27b_sarvam-bulbul-v4-flash.log` (the LLM part of the log name now follows the provider and model; Gemini keeps `flash-lite`, so older logs continue).

## How it works
- `llm.py` keeps the same interface (`stream_reply`, `warmup`, `user_step`, `model_step`). History stays in Gemini's format and is converted to OpenAI messages (`model` → `assistant`) for Groq / Cerebras.
- Streaming `POST /chat/completions` with `stream_options.include_usage` for token counts (reasoning tokens are already inside `completion_tokens`).
- **One kept-alive HTTP connection** per server process. Warm-up is a free `GET /models` (no tokens), which opens the TLS connection before the first turn.
- Normal chat (`/api/chat`) uses the same provider.

## Change log

### Change 1: Groq / Cerebras behind `LLM_PROVIDER` (2026-11-03)
- Smoke test through `llm.py` (warm-up, then a 3-message history): **Groq first token 125 ms**, Cerebras 465 ms; tokens and ₹ recorded (about ₹0.02–0.03 per reply at list price).

**Result:** pending live test (comparison page, headphones). Watch: first sound from voice end (approach 3: 2.45–2.83 s, up to 4.2 s), Tamil quality, Groq free-tier rate limits.

**Live test result for Change 1** (comparison page, session `e267b053`, 106 s, 4 turns: English greeting, 2 Tamil, 1 English; Groq `qwen/qwen3.8-27b`)

| Turn | STT final after `speech_end` | LLM first token (after STT final) | TTS first audio | First sound from voice end |
|---|---|---|---|---|
| 1 (English) | 232 ms | **267 ms** | 361 ms | **1.78 s** |
| 2 (Tamil) | 309 ms | **383 ms** | 573 ms | 2.20 s |
| 3 (Tamil) | 340 ms | **489 ms** | 714 ms | 2.48 s |
| 4 (English) | 350 ms | **246 ms** | 308 ms | **1.81 s** |

| Cost (106 s) | Ours | Live · full | Live · gated |
|---|---|---|---|
| Total | **₹0.92 (₹0.52/min)** | ₹1.90 (₹1.07/min) | ₹1.84 (₹1.04/min) |

- **Speed: LLM first token 0.25–0.49 s after the final transcript** (Flash-Lite: about 1.1–2.1 s). First sound **1.78–2.48 s** from voice end (approach 3: 2.45–4.2 s); Live in the same session 1.19–1.56 s. The user: "almost equal to Live".
- **English quality matches Live** (M sand / P sand answer correct and natural).
- ❌ **Tamil quality is bad** (user verdict): poor sentence framing, odd and wrong words (e.g. "மண்பாறை", "முற்களை"). Qwen 27B is weak at Tamil; Flash-Lite's Tamil was clearly better.
- Cost: LLM ₹0.015–0.05 per turn at list price (₹0 on the free tier); TTS still the biggest part (₹0.18–0.23 per Tamil reply).
- **Next:** keep Groq's speed for English, but fix Tamil (see options in the reply / next change).

### Change 2: pick the model stack in the UI instead of `.env` (2026-11-14)
- **Why:** switching approaches meant editing `.env` and restarting the server, which is slow when comparing and when showing the project to others.
- **What:** both pages show dropdowns for **Approach** (presets 1c, 2, 3, 4) and **STT / LLM / TTS / Voice**. Options: STT Sarvam `saaras:v4` / `saaras:v3-realtime` / Gemini `gemini-3.5-transcribe-live`; LLM Gemini Flash-Lite, Groq Qwen 3.8 27B / gpt-oss-120b / gpt-oss-20b, Cerebras Qwen 3.8 27B / gpt-oss-120b; TTS Sarvam Bulbul v4-flash (6 voices) / Gemini 3.8 Flash-Lite TTS (6 voices). Providers without a key in `.env` are disabled.
- **How:** the browser opens `WS /live?stt=…&llm=…&tts=…&voice=…`; the server builds a per-session `Stack` (`config.stack_from`, unknown values fall back to `.env`) and passes it to STT, LLM, TTS, cost and log naming. `GET /api/options` serves the choices. The selection is locked while live mode runs and remembered in the browser. `.env` values are now only the default selection.
- **Check:** temp server: `/api/options` lists all models; a live socket with Sarvam STT + Groq + Gemini TTS (voice Puck) started on that stack, warmed up, and logged to `sarvam-saaras-v4_groq-qwen3.8-27b_flash-lite-tts.log`; `/api/chat` with Groq streamed a reply.

**Result:** pending the user's test in the browser.

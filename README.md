# Voice-to-Voice: Live-like voice agent without Live models

**Goal:** get the low-latency, real-time conversation feel of native "Live" voice models (Gemini Live, GPT Realtime) with a cascaded **STT → LLM → TTS** pipeline, so each stage can be swapped, cost can be controlled, and there is no dependency on a single Live model.

Each approach (a stack of models/providers) is tested with the same app and measured the same way. This README compares the results; each approach has its own detailed write-up in [`docs/`](docs/).

## How it works
```
Browser mic ─▶ VAD gate ──PCM (only while speaking)──▶ STT (streaming) ──text──▶ LLM (streaming) ──sentences──▶ TTS (streaming) ──PCM──▶ Browser speaker
```
- Every stage streams and the stages overlap. The first few words of the reply go to TTS as soon as they arrive.
- **Barge-in:** if the user speaks while the bot is talking, the bot stops.
- **VAD gate:** the browser only streams mic audio while the user is speaking; the STT connection stays open. That way STT isn't billed for silence or while the bot is talking.
- **Multilingual:** language is auto-detected per message, and the bot replies in the same language (native script for Indian languages), even when the user switches mid-conversation.
- A FastAPI backend plus a simple test UI (`test-ui/`), with a **mic** mode (record → transcribe → chat) and a **live** mode (full voice conversation).
- Every turn is logged to `logs/usage.log` as JSON lines: date/time, latency (ms) per stage, tokens per model, and cost in INR.

## Approaches compared

| # | Stack (STT → LLM → TTS) | First sound* | LLM first token | TTS first audio** | Cost (₹/min)*** | Status | Details |
|---|---|---|---|---|---|---|---|
| 1a | `gemini-3.5-transcribe-live` → `gemini-3.5-flash-lite` → `gemini-3.8-flash-lite-tts` (Interactions API) | ~9.5 s | 4.0–6.5 s | 4.2–5.5 s | ~₹1.3 | Tested ❌ too slow | [docs](docs/Gemini-3.5-tran-3.5-flash-lite-3.8-flash-lite-tts.md) |
| 1b | same models, **`generate_content_stream`** for LLM + TTS | **~2.9 s** | 1.4–1.5 s | 1.2–1.5 s | ~₹1.15 | Tested ✅ | [docs](docs/Gemini-3.5-tran-3.5-flash-lite-3.8-flash-lite-tts.md) |
| 1c | 1b + **browser VAD gate** (mic audio sent to STT only while the user speaks) | **~2.4 s** | 0.85–1.4 s | 0.9–1.3 s | **~₹0.82** | Tested ✅ current | [docs](docs/Gemini-3.5-tran-3.5-flash-lite-3.8-flash-lite-tts.md) |
| ref | `gemini-3.8-live` (native Live, for comparison) | < 1 s (expected) | n/a | n/a | ~₹1.5 (estimate; ~₹1.2 with the same gate) | Not tested | n/a |

\* First sound = time from the end of the user's speech (final transcript) until the bot's first audio.
\** Time from sending text to TTS until its first audio chunk.
\*** Total cost ÷ live-session minutes, at the `USD_INR` rate set in `.env`.

## Key findings so far
- **Approach 1 (all Gemini):**
  - STT is fast (about 250–400 ms to finalize).
  - The LLM first token (4–6 s) and TTS first audio (4–5 s) are each about 10 times slower than expected. That is not caused by thinking (0 thought tokens) or prompt size.
  - Cost is about the same as native Gemini Live, because live STT bills every second the mic is open (about 67% of the cost).
  - **The Interactions API added about 3.5–4 s per call.** Switching the LLM and TTS to `generate_content_stream` (1b) cut first sound from about 9.5 s to **about 2.9 s**.
  - It is still slower than native Live (under 1 s). What remains is the LLM first token (about 1.5 s) plus TTS first audio (about 1.3 s).
  - **Browser VAD gate (1c):** only about 26% of the open-mic time is sent to STT, so STT cost fell by about 74%. The total is **about ₹0.82/min, about 46% cheaper than native Live** (about 30% cheaper even if Live used the same gate). First sound is about 2.4 s, and the user noticed no added lag.

## Metrics recorded for every approach
- Latency (ms): STT finalize, LLM first token, TTS first audio, first sound, total
- Tokens per model (input / output / thinking)
- Cost in INR per turn and per session
- Notes on quality (transcription errors, voice naturalness, interruptions)

## Run
```bash
cd live-recreation
python -m venv venv && venv\Scripts\activate
pip install -r requirements.txt
# .env -> GOOGLE_API_KEY=...   USD_INR=94.77
uvicorn main:app --reload --port 8000
```
Open http://localhost:8000.

## Repo layout
```
config.py  stt.py  llm.py  tts.py  pipeline.py  main.py  usage.py   backend (current approach)
test-ui/                                                           test web UI
docs/                                                              one write-up per approach
logs/usage.log                                                     raw test records (JSON lines)
```

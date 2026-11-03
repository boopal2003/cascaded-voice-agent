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
- **Text synced to voice:** in live mode each sentence of the reply appears on screen when its audio starts playing, as in Live.
- **Multilingual:** language is auto-detected per message, and the bot replies in the same language (native script for Indian languages), even when the user switches mid-conversation.
- A FastAPI backend plus a simple test UI (`test-ui/`), with a **mic** mode (record → transcribe → chat) and a **live** mode (full voice conversation).
- Every turn is logged as JSON lines (date/time, latency in ms per stage, tokens per model, cost in INR), one file per pipeline in `logs/`.

## Approaches compared

| # | Stack (STT → LLM → TTS) | First sound* | LLM first token | TTS first audio** | Cost (₹/min)*** | Status | Details |
|---|---|---|---|---|---|---|---|
| 1a | `gemini-3.5-transcribe-live` → `gemini-3.5-flash-lite` → `gemini-3.8-flash-lite-tts` (Interactions API) | ~9.5 s | 4.0–6.5 s | 4.2–5.5 s | ~₹1.3 | Tested ❌ too slow | [docs](docs/Gemini-3.5-tran-3.5-flash-lite-3.8-flash-lite-tts.md) |
| 1b | same models, **`generate_content_stream`** for LLM + TTS | **~2.9 s** | 1.4–1.5 s | 1.2–1.5 s | ~₹1.15 | Tested ✅ | [docs](docs/Gemini-3.5-tran-3.5-flash-lite-3.8-flash-lite-tts.md) |
| 1c | 1b + **browser VAD gate** (mic audio sent to STT only while the user speaks), warm-up, text synced to voice | **~2.2–2.4 s** | 0.85–1.4 s | 0.9–1.3 s | **~₹0.63–0.82** | Tested ✅ current | [docs](docs/Gemini-3.5-tran-3.5-flash-lite-3.8-flash-lite-tts.md) |
| ref | `gemini-3.8-live` (native Live, for comparison) | < 1 s (expected) | n/a | n/a | ~₹1.5 (estimate; ~₹1.2 with the same gate) | Not tested | n/a |

\* First sound = time from the end of the user's speech (final transcript) until the bot's first audio.
\** Time from sending text to TTS until its first audio chunk.
\*** Total cost ÷ live-session minutes, at the `USD_INR` rate set in `.env`.

## Key findings so far
- **Approach 1 (all Gemini):**
  - STT is fast (about 250–400 ms to finalize).
  - In 1a, the LLM first token (4–6 s) and TTS first audio (4–5 s) were each about 10 times slower than expected. That is not caused by thinking (0 thought tokens) or prompt size.
  - In 1a/1b, cost was about the same as native Gemini Live, because live STT bills every second the mic is open (about 67% of the cost).
  - **The Interactions API added about 3.5–4 s per call.** Switching the LLM and TTS to `generate_content_stream` (1b) cut first sound from about 9.5 s to **about 2.9 s**.
  - It is still slower than native Live (under 1 s). What remains is the LLM first token (about 1.5 s) plus TTS first audio (about 1.3 s).
  - **Browser VAD gate (1c):** only about 26% of the open-mic time is sent to STT, so STT cost fell by about 74%. The total is **about ₹0.82/min, about 46% cheaper than native Live** (about 30% cheaper even if Live used the same gate). First sound is about 2.4 s, and the user noticed no added lag.
  - **Tried and dropped:** priority tier (−0.2 s at 1.8× cost) and speculative LLM start on interim transcripts (0 hits: Gemini's final transcript arrives as early as the interim we could use).
  - **Latest session cost:** ₹1.19 for 112 s (STT ₹0.43, LLM ₹0.05, **TTS ₹0.70 = 59%**, warm-up ₹0.01), vs about ₹2.27 on native Live as usually used.
  - **Cost target:** **₹0.60–0.80 per 2-minute conversation** (now about ₹1.2–1.3), to leave room for large prompts and context later.
  - **Remaining limit:** TTS first audio (1.0–1.7 s) is now the biggest delay and the biggest cost, followed by the LLM first token (1.1–1.3 s). **Next: approach 2 with a faster streaming TTS.**

## Comparison page: ours vs native Live (real numbers)
`http://localhost:8000/comparision` is a split screen for testing. The normal page (`/`) never runs these extra sessions.
- **Ours:** the only pipeline you hear.
- **Gemini 3.8 Live · full:** native `gemini-3.8-live` fed **all** mic audio (normal Live usage). Muted, text only.
- **Gemini 3.8 Live · gated:** the same model fed only the audio our VAD gate lets through. Muted, text only.
- Each Live session runs only if enabled in `.env` (off by default):
  ```
  COMPARE_LIVE_FULL=true
  COMPARE_LIVE_GATED=true
  ```
- **🔊 listen switch:** exactly one column is audible (default: Ours). Clicking 🔊 on another column plays that pipeline's real voice and mutes the others. All three keep running, logging and billing the same either way.
- Each column shows per-turn first-sound time (from when the user stopped speaking, the same reference for all), tokens and ₹, plus totals. Live cost uses **Google's real per-turn `usage_metadata`**, including the conversation context it re-bills every turn, not an estimate.
- **Use headphones:** otherwise the Live sessions hear our bot's voice. Answers will differ (different model and turn-taking), so compare cost and speed, not wording. A comparison run costs about 3× a normal test.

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
logs/gemini-transcribe_flash-lite_flash-lite-tts.log               our pipeline (JSON lines)
logs/gemini-3.8-live_full.log / gemini-3.8-live_gated.log         native Live, comparison page only
```

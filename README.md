# Voice-to-Voice: Live-like voice agent without Live models

**Goal:** get the low-latency, real-time conversation feel of native "Live" voice models (Gemini Live, GPT Realtime) with a cascaded **STT → LLM → TTS** pipeline, so each stage can be swapped, cost can be controlled, and there is no dependency on a single Live model.

Each approach (a stack of models/providers) is tested with the same app and measured the same way. This README compares the results; each approach has its own detailed write-up in [`docs/`](docs/).

## How it works
```
Browser mic ─▶ VAD gate ──PCM (only while speaking)──▶ STT (streaming) ──text──▶ LLM (streaming) ──sentences──▶ TTS (streaming) ──PCM──▶ Browser speaker
```
- Every stage streams and the stages overlap. The first few words of the reply go to TTS as soon as they arrive.
- **Barge-in:** if the user speaks while the bot is talking, the bot stops.
- **VAD gate:** the browser only streams mic audio while the user is speaking; the STT connection stays open. That way STT isn't billed for silence or while the bot is talking. Speech is detected with **Silero VAD** (neural, in the browser) so room noise doesn't hold the gate open; it falls back to a loudness check if Silero can't load.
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
| 2 | **Sarvam `saaras:v3-realtime` → `saaras:v4` + keyterms, manual endpointing (Change 2)** → `gemini-3.5-flash-lite` → `gemini-3.8-flash-lite-tts` (1c with only the STT swapped) | ~3.0–3.6 s† (Change 3) | 1.3 s | ~0.8–1.0 s | **~₹0.49** | Tested ✅ current (most accurate in noise) | [docs](docs/Sarvam-saaras-v3-realtime_3.5-flash-lite_3.8-flash-lite-tts.md) |
| 3 | Sarvam `saaras:v4` → `gemini-3.5-flash-lite` → **Sarvam `bulbul:v4-flash`** (approach 2 with only the TTS swapped) | **~2.5–2.8 s**† (up to 4.2 s when the LLM is slow) | 1.1–2.7 s | **~0.4 s** | ~₹0.31–0.54 (promo price) | Tested ✅ current (voice OK) | [docs](docs/Sarvam-saaras-v4_3.5-flash-lite_Sarvam-bulbul-v4-flash.md) |
| 4 | Sarvam `saaras:v4` → **Groq `qwen/qwen3.8-27b`** (or Cerebras `qwen-3.8-27b`), thinking off → Sarvam `bulbul:v4-flash` (approach 3 with only the LLM swapped) | **~1.8–2.5 s**† | **0.25–0.49 s** (Groq) | ~0.3–0.7 s | ~₹0.52 (list price; ₹0 LLM on Groq free tier) | Tested ⚠️ English ≈ Live, **Tamil quality bad** | [docs](docs/Sarvam-saaras-v4_groq-qwen3.8-27b_Sarvam-bulbul-v4-flash.md) |
| ref | `gemini-3.8-live` (native Live, measured on `/comparison`) | **~0.8–1.5 s**† | n/a | n/a | **~₹1.09** (full) / ~₹1.08 (gated) | Measured ✅ | [approach 2 doc](docs/Sarvam-saaras-v3-realtime_3.5-flash-lite_3.8-flash-lite-tts.md) |

\* First sound = time from the end of the user's speech (final transcript) until the bot's first audio.
\** Time from sending text to TTS until its first audio chunk.
\*** Total cost ÷ live-session minutes, at the `USD_INR` rate set in `.env`.
† Measured from when the user stopped speaking (client VAD), the same reference for ours and Live on the comparison page. Earlier rows are measured from the final transcript, so they read about 0.3–0.9 s lower.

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
`http://localhost:8000/comparison` is a split screen for testing. The normal page (`/`) never runs these extra sessions.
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

## Switching approaches
**From the UI (no restart):** both pages (`/` and `/comparison`) have dropdowns for **Approach** (presets 1c / 2 / 3 / 4) and **STT / LLM / TTS / Voice**, so any mix can be picked. The choice is sent when live mode starts and stays fixed for that session (end live, change, start again). Normal chat and the speaker icon use the selected LLM / TTS too. Providers without an API key in `.env` show as disabled. Each combination still writes its own log in `logs/`, and costs use the selected models' prices.

**Defaults (`.env`, what the dropdowns start with):** `STT_PROVIDER=gemini|sarvam`, `LLM_PROVIDER=gemini|groq|cerebras` and `TTS_PROVIDER=gemini|sarvam`: approach 1 = gemini/gemini/gemini, approach 2 = sarvam/gemini/gemini, approach 3 = sarvam/gemini/sarvam (needs `SARVAM_API_KEY`), approach 4 = sarvam/groq (or cerebras)/sarvam (needs `GROQ_API_KEY` / `CEREBRAS_API_KEY`). Optional `LLM_MODEL` and `LLM_REASONING_EFFORT` override the defaults. Each combination writes its own log in `logs/`.

- **Approach 2 vs real Live (first side-by-side test):** ours ₹0.75 vs Live ₹1.37 for the same 76 s conversation, so **about 45% cheaper**. Live is still faster (about 0.8–1.5 s vs 2.0–3.2 s to first sound). Live's cost is mostly output audio plus context re-billed every turn, so the VAD gate barely helps it.

- **Approach 2 + Silero gate (noisy room):** ours ₹0.53 vs Live full ₹2.00 vs Live gated ₹1.46 for the same 65 s, so **about 64–74% cheaper**, and the only one with all transcripts correct (Live heard "M sand vs P sand" as "Samsung vs pizza"). Live is still faster: about 1.2–2.0 s vs our 3.0–3.6 s from voice end.

- **Longer test (104 s, second speaker):** Live re-bills the whole conversation every turn, so its per-turn cost grew ₹0.19 → ₹0.88 (**₹2.2–2.6/min**), while ours stayed flat at **₹0.54/min**. Pause-heavy speech split turns in all three pipelines; `hangoverMs` stays 900 ms for slower speakers.

## Metrics recorded for every approach
- Latency (ms): STT finalize, LLM first token, TTS first audio, first sound, total
- Tokens per model (input / output / thinking)
- Cost in INR per turn and per session
- Notes on quality (transcription errors, voice naturalness, interruptions)

## Run
Requires Python 3.10+. Only a Gemini API key is required; Sarvam, Groq and Cerebras keys unlock the other approaches.

```bash
git clone https://github.com/boopal2003/cascaded-voice-agent.git
cd cascaded-voice-agent
python -m venv venv
# Windows: venv\Scripts\activate    macOS/Linux: source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env    # then add your API keys (Windows: copy .env.example .env)
uvicorn main:app --reload --port 8000
```
Open http://localhost:8000 (the mic needs `localhost` or https). Use headphones so the bot doesn't hear itself.

To deploy on a server with Docker and automatic HTTPS, see [DEPLOY.md](DEPLOY.md).

Each session writes JSON-lines logs (latency, tokens, cost, transcripts) to `logs/`, which is git-ignored.

## Repo layout
```
config.py  stt.py  llm.py  tts.py  pipeline.py  main.py  usage.py   backend (current approach)
test-ui/                                                           test web UI
docs/                                                              one write-up per approach
logs/                                                              created at runtime, one JSON-lines file per STT/LLM/TTS combination (git-ignored)
```

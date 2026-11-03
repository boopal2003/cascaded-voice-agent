# Approach 3: Sarvam `saaras:v4` → `gemini-3.5-flash-lite` → Sarvam `bulbul:v4-flash`

Approach 2 (Sarvam STT, Silero VAD gate, manual endpointing, warm-up, text synced to voice) with **only the TTS changed**, from Gemini `gemini-3.8-flash-lite-tts` to Sarvam **Bulbul V4 Flash**.

## Why
- After approach 2, TTS was the biggest piece of the remaining latency: Gemini TTS first audio about 0.8–1.0 s, out of about 3.3 s from voice end. Native Live answers in about 1 s.
- Sarvam advertises **<250 ms time-to-first-audio** for Bulbul V4 Flash. It has Indian voices, streams over WebSocket, and we already have Sarvam credits.
- **Cost is not the reason:** Bulbul V4 Flash is ₹1.00 per 1,000 characters (half-price promo until 2026-11-12, then about ₹2.00). Gemini TTS is about ₹0.014 per second of speech and doubles on 2027-01-01. At the promo price they are about the same.

## Voice choice
- Valid `bulbul:v4-flash` speakers (from the API's own error list): the **only Tamil voices are male** (`aravind_ta_ads`, `aravind_ta_suspense`, `gokul_ta_narration`, `vijay_ta_narration`). Female voices that cover several languages (Ritu, Simran, Ishita, Sanchita, Shalini, Roopa) cover English and Hindi (some also English-Hindi mix, Marathi or Bengali), **not Tamil**.
- A female voice with `target_language_code=ta-IN` works (API accepts it, tested with `ritu_hi_conversation` and `simran_en_conversation`), but it sounds accented.
- **Decision (user):** one female voice for every language, **`ritu_hi_conversation`**, accepted with the accent. We test latency and cost first, then decide.

## Setup
`.env`:
```
STT_PROVIDER=sarvam
TTS_PROVIDER=sarvam                       # gemini = approaches 1/2
SARVAM_API_KEY=...
SARVAM_TTS_SPEAKER=ritu_hi_conversation   # optional
SARVAM_TTS_MODEL=bulbul:v4-flash          # optional
SARVAM_TTS_INR_PER_1K_CHARS=1.0           # optional; set 2.0 after the promo ends (2026-11-12)
```
Log: `logs/sarvam-saaras-v4_flash-lite_sarvam-bulbul-v4-flash.log` (the log file name now encodes both the STT and TTS provider/model).

## How it works
- `tts.py` has one "TTS for one reply" interface: `new_tts_turn(pool).say(sentence, usage, on_first) → queue of PCM chunks (None = end)` and `close()`. The pipeline plays the queues in sentence order whatever the provider.
  - `GeminiTTSTurn`: one `generate_content_stream` call per sentence, all in parallel (unchanged behaviour).
  - `SarvamTTSTurn`: all sentences of a reply on **one WebSocket** (`wss://api.sarvam.ai/text-to-speech/ws?model=bulbul:v4-flash&send_completion_event=true`). It sends `config` once (language from the reply's script), then `text` + `flush` per sentence. Sarvam answers in order with one `final` event per flush, which routes audio to the right sentence queue.
- **Pre-opened socket (`SarvamPool`):** opening the Sarvam socket takes **about 0.5–0.7 s** (measured), so each live session keeps one connected socket ready. A reply takes it and a replacement starts connecting right away. Keep-alive `ping` every 10 s. On interruption the reply's socket is just closed.
- **Audio:** `output_audio_codec=linear16`, 24 kHz, the same raw PCM16 our browser player uses (the default `wav` codec puts a RIFF header on the stream).
- **Language:** from the reply text's script (Tamil → `ta-IN`, Devanagari → `hi-IN`, Telugu, Kannada, Malayalam, Bengali, Gujarati, Punjabi, Odia; otherwise `en-IN`). It affects number and entity reading.
- **Cost:** per character (`usage.cost_inr` for `bulbul*` models). Warm-up for Sarvam TTS is the pool itself (no extra synthesis call).
- Normal chat speaker icon (`/api/tts`) also uses Sarvam when `TTS_PROVIDER=sarvam` (one-shot socket).

## Change log

### Change 1: Bulbul V4 Flash behind `TTS_PROVIDER` (2026-11-03)

**Measurements before building** (direct WebSocket, one sentence each)

| Test | Connect | First audio after text sent | Total to first audio |
|---|---|---|---|
| Tamil sentence, `wav` | 683 ms | 627 ms | 1,310 ms |
| English sentence, `wav` | 512 ms | 194 ms | 705 ms |
| English sentence, `linear16` | 518 ms | 742 ms | 1,260 ms |

→ The handshake is as slow as the synthesis itself, which is why the socket is pre-opened. First audio after the text is sent varies (0.2–0.7 s).

**Smoke test of the built code** (`SarvamPool` + `SarvamTTSTurn`, voice `ritu_hi_conversation`, sentences sent about 150 ms apart like the LLM)

| Reply | First audio (#1 / #2 / #3) | All audio received | Speech length | Chars | Cost |
|---|---|---|---|---|---|
| Tamil, 3 sentences (first reply, pool ready for 1.5 s) | **519** / 982 / 1,525 ms | 2,234 ms | 6.9 s | 102 | ₹0.102 |
| English, 2 sentences (2nd reply, replacement socket) | **1,120** / 2,594 ms | 3,712 ms | 6.5 s | 74 | ₹0.074 |
| Tamil, 1 short sentence (3rd reply) | **2,192** ms | 6,619 ms | 1.7 s | 23 | ₹0.023 |

- Order and routing work (each sentence's audio goes to its own queue, completion events count correctly), as do language switching per reply and per-character cost.
- **First reply 519 ms** to first audio (vs Gemini TTS about 0.8–1.0 s).
- ⚠️ **Later replies got slower** (1.1 s, then 2.2 s, and 6.6 s to finish a 1.7 s sentence). Possible causes, not yet confirmed:
  - pre-opened sockets degrading while idle;
  - Sarvam rate or concurrency limits on our plan (pay-as-you-go: 60 requests/min for REST, WebSocket limits not published);
  - plain server-side variance.
  - **To check in the live test** (server `[timing] tts #n first audio` lines). If confirmed, try connecting fresh per reply right when the LLM starts (overlaps the about 0.6 s handshake with the about 1.1 s LLM first token) instead of keeping an idle socket.
- **Cost per second of speech:** Tamil ₹0.015/s, English ₹0.011/s at the promo price, about the same as Gemini TTS (₹0.014/s). After the promo, about 2× Gemini's current price.

**Result:** pending live test (comparison page, headphones).

**Live test result for Change 1** (comparison page, 2 sessions; voice `ritu_hi_conversation`; the user's verdict: "voice is fine")

Session `c06d8bd2` (75 s, English, 3 turns):

| Turn | STT final after `speech_end` | LLM first token | TTS sent → first audio | First sound from voice end |
|---|---|---|---|---|
| 1 | 319 ms | 1,389 ms | **375 ms** | 2.67 s |
| 2 | 269 ms | 1,472 ms | **398 ms** | 2.83 s |
| 3 | 413 ms | 1,111 ms | **409 ms** | 2.45 s |

Session `d6edde78` (127 s, English + Tamil, 5 turns): TTS sent → first audio **1,244 / 784 / 449 / 480 ms**; LLM first token **1.6–2.7 s** (slow this session); STT final 0.34–1.3 s; first sound from voice end **3.3–4.2 s**.

| Cost | Ours | Live · full | Live · gated |
|---|---|---|---|
| Session `c06d8bd2` (75 s) | **₹0.39 (₹0.31/min)** | ₹1.45 (₹1.18/min) | ₹0.78 (₹0.63/min) |
| Session `d6edde78` (127 s) | **₹1.14 (₹0.54/min)** | ₹1.64 (₹0.80/min) | ₹2.10 (₹1.02/min) |

- **Bulbul is faster than Gemini TTS:** usually **0.37–0.48 s** to first audio vs about 0.8–1.0 s, a saving of about 0.5 s. The degradation seen in the smoke test didn't show up as a trend live, apart from one 1.24 s first reply in session 2.
- Best first sound so far: **2.45–2.83 s from voice end** (approach 2 was about 3.0–3.6 s). Live is still about 1.2–1.9 s.
- **The bottleneck is now the LLM:** Flash-Lite first token 1.1–2.7 s, plus the fixed 0.9 s gate hangover.
- **TTS is now the biggest cost:** Bulbul is charged per character, so Tamil replies are long in characters (₹0.15–0.28 per reply). In session 2, TTS was ₹0.86 of ₹1.14. It doubles after the promo (2026-11-12).
- Later sentences of a reply arrive sequentially (e.g. #3 at 6–9 s), because one socket synthesizes in order. That's fine as long as earlier sentences are still playing; no audible gaps were reported.
- UI: the comparison page stats now show **live time** (session clock) and **₹/min** instead of "avg first sound".

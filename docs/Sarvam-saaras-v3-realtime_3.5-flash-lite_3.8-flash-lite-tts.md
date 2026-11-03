# Approach 2: Sarvam `saaras:v3-realtime` → `gemini-3.5-flash-lite` → `gemini-3.8-flash-lite-tts`

Same app as approach 1 (1c: VAD gate, warm-up, early first TTS chunk, text synced to voice). **Only the live STT changes**, so any difference in latency, cost or accuracy comes from the STT.

## Why
- In approach 1c, STT was about 36% of the cost (Gemini `transcribe-live`, about $0.009/min ≈ ₹51/hr of audio sent).
- Sarvam is built for Indian languages, streams in real time, and costs **₹30/hr**, billed per second (≈ −40%).
- It has a `codemix` mode (English words in Latin, Indic words in native script) that fits code-mixed speech like Tamil + English.
- Gemini STT sometimes wrote Tamil in English letters and misheard terms ("P sand" → "V sand").
- Soniox (~$0.12/hr, ≈ −78%) is the next candidate. It was not tried yet because it has no free credits.

## Setup
`.env`:
```
STT_PROVIDER=sarvam          # gemini = approach 1
SARVAM_API_KEY=...
SARVAM_STT_MODE=codemix      # optional: transcribe | codemix | translit | verbatim
SARVAM_SILENCE_MS=600        # optional: Sarvam VAD silence before a final (must be < client hangoverMs 900)
```
`pip install sarvamai` (added to requirements). The mic button (clip transcription) still uses Gemini.

## How it works
- `stt.py` has one live STT interface for both providers: `send_audio`, `end_utterance`, `events()` → `("interim" | "final", text)`, with `GeminiLiveSTT` and `SarvamRealtimeSTT` behind it. `pipeline.py` no longer knows which provider is used.
- Sarvam connection: `client.speech_to_text_realtime_streaming.connect(model="saaras:v3-realtime", language_code="auto", mode=codemix, stream_type="fast", sample_rate=16000, silence_duration_ms=600)`.
  - `transcript.partial` → interim (live text + barge-in); `transcript.final` → final (starts the bot turn).
  - **Finalization:** Sarvam's `flush` only works with manual endpointing, so we use its default **VAD endpointing**. Our client gate keeps sending about 900 ms of trailing audio after the voice stops, and Sarvam's VAD finalizes after 600 ms of that silence. `end_utterance()` is a no-op.
  - Keep-alive `ping` every 10 s, because no audio is sent while the gate is closed and Sarvam closes idle sockets (code 1008).
- Cost: `usage.INR_PER_MIN["saaras:v3-realtime"] = 0.5` (₹30/hr) × minutes of audio sent. The pricing page lists ₹30/hr for STT and doesn't price the realtime endpoint separately, so confirm on the Sarvam usage dashboard.
- Log: `logs/sarvam-saaras-v3-realtime_flash-lite_flash-lite-tts.log` (same fields as approach 1, plus `stt.provider`).

## Change log

### Change 1: Sarvam realtime STT behind a provider switch (2026-11-03)
- **What changed:**
  - `stt.py` provider adapters.
  - `config.py`: `STT_PROVIDER`, `SARVAM_*`; `STT_LIVE_MODEL` = `saaras:v3-realtime` when using Sarvam.
  - `usage.py`: INR-per-minute pricing and a log file per provider.
  - `pipeline.py`: uses the common interface.
- **Smoke test** (outside the app; Gemini-TTS audio, naively downsampled 24 → 16 kHz, sent in real-time 100 ms chunks plus 900 ms of silence):
  - English "Hello, can you tell me the difference between M sand and P sand?":
    - Partials streamed while speaking. They were cumulative per utterance; the text sometimes restarted or repeated words mid-way, but the final was clean.
    - **Final 477 ms after the audio ended**, with the exact text.
  - Same connection, second utterance in Tamil: wrong final ("Google.com"). That's probably the poor-quality downsampled TTS clip plus auto language detection on a short utterance. **Needs a real-voice test**; if Tamil stays poor, try `language_code="ta-IN"` or `saaras:v4`.
  - Multiple utterances on one connection: ✅
- **Result:** pending live test.

**Live test result for Change 1, on the comparison page vs native `gemini-3.8-live`** (session `6dede58d`, about 76 s, headphones; English + Tamil + Tanglish; first sound measured from when the user stopped speaking, the same reference for all columns)

| | Ours (Sarvam STT) | Live · full | Live · gated |
|---|---|---|---|
| Total cost | **₹0.754** | ₹1.370 | ₹1.359 |
| ₹ per minute | **~₹0.59** | ₹1.09 | ₹1.08 |
| First sound per turn | 3.23 s / 7.11 s (split question, see below) / 2.03 s | 1.34 / 0.78 / 1.45 s | 1.20 / 0.78 / 1.51 s |
| Mic audio sent | 0.54 min (`sent_ratio` 0.42) | 1.22 min (0.97) | 0.48 min (0.38) |

- **Cost:** ours is **about 45% cheaper than real Live** (₹0.75 vs ₹1.37). STT ₹0.27 (Sarvam ₹30/hr) + LLM ₹0.04 + TTS ₹0.44 + warm-up ₹0.01.
- **Real Live cost (first measurement):** about ₹1.09/min. The **gate barely helps Live** (₹1.36 vs ₹1.37), because its cost is mostly output audio ($12/1M) plus the conversation re-billed every turn (input grew 719 → 945 → 1,486 tokens).
- **Latency:** Live answers in about **0.8–1.5 s** after the user stops; ours takes about **2.0–3.2 s** when the turn isn't split. The gap is still the LLM first token (0.7–1.3 s) plus TTS first audio (about 1.0 s).
- **STT finals:** 187 ms after the client `speech_end` (Sarvam's VAD usually finalizes *before* our 900 ms gate closes), vs about 300–450 ms with Gemini.
- **Problem: Sarvam's VAD splits sentences.** With `SARVAM_SILENCE_MS=600`, "So, can you tell me the difference between M sand and P sand?" became three finals ("So, can you tell me…", "listen", "I mean,"). Two turns were interrupted, and the reply finally started on the fragment "I mean," (7.1 s from voice end). Our own gate (900 ms) didn't split it.
- **Tamil:** codemix output looked natural ("என் வீட்டுக்கு lines போட்டா நல்லா இருக்குமா…"), but it misheard **"blinds" → "lines"**. Live gated heard "பிளைண்ட்ஸ்" correctly; Live full returned romanized Tamil.
- **Next for this approach:**
  1. Use Sarvam **manual endpointing**: send `speech_start` / `speech_end` from our gate, so Sarvam finalizes exactly when our gate closes and only one setting (`hangoverMs`) controls turn ends. The alternative is raising `SARVAM_SILENCE_MS` to about 800 together with the client `hangoverMs`.
  2. Try `saaras:v4` with `keyterms` (e.g. blinds, curtains, M sand, P sand) for domain words.

### Change 2: Manual endpointing + `saaras:v4` with keyterms (2026-11-03)

**What changed**
- **Manual endpointing** (`endpointing="manual"`): the server sends Sarvam `speech_start` on the client's `speech_start` and `speech_end` on the client's `speech_end` (or mute). Sarvam finalizes only when **our** gate closes. Its own VAD (and `SARVAM_SILENCE_MS`) is no longer used, so `hangoverMs` (900 ms) is the single setting for turn ends. The STT interface gained `start_utterance()` (no-op for Gemini).
- **Model `saaras:v4`** (`.env` `SARVAM_STT_MODEL`, default `saaras:v4`; `saaras:v3-realtime` still selectable), with **`keyterms`** from `.env` `SARVAM_KEYTERMS` (comma-separated, up to 50). Default: `blinds,curtains,wallpaper,M sand,P sand,Coimbatore`.
- Log file now follows the model: `logs/sarvam-saaras-v4_flash-lite_flash-lite-tts.log` (v3-realtime results stay in their own file).
- Cost: `saaras:v4` is assumed to be the same ₹30/hr (not listed separately); verify on the Sarvam usage page.

**Why**
- Change 1 test: Sarvam's VAD (600 ms) split one question into three turns, and "blinds" was heard as "lines".

**Smoke test** (TTS audio sent in real time, `saaras:v4`, manual endpointing)

| Utterance | Result |
|---|---|
| "So, can you tell me the difference" + **700 ms pause** + "between M sand and P sand?" | **One** final: "So can you tell me the difference between M sand and P sand?", **322 ms after `speech_end`** |
| "Should I use blinds or curtains in my bedroom?" | Final **"…blinds or curtains…"** (correct), **130 ms after `speech_end`** |

- Partials still stream on `saaras:v4` + `stream_type=fast`.
- **Trade-off:** the final now comes after our 900 ms gate plus about 0.1–0.3 s. With Sarvam's own VAD it often arrived before the gate closed (Change 1: 187 ms after `speech_end`, sometimes earlier). So turns end slightly later but no longer split. If that feels slow, lower the client `hangoverMs` (e.g. 700) and re-check for splits.

**Result:** pending live test.

**Live test result for Change 2** (session of about 30 s, slightly noisy room): ❌ the bot never spoke.
- `sent_ratio` **0.999**: room noise kept the loudness gate open the whole time. With manual endpointing, Sarvam then had no turn end except our gate.
- Sarvam turned the noise into small partials ("ஆ"). Our barge-in treats **any** partial as the user interrupting, so both replies were cancelled after the LLM answered (0.9 s) but before TTS audio arrived (about 1 s).
- Native Live in the same room also "heard" noise (German "Schloss Albrechtsberg"), but its trained VAD didn't cancel its own replies.
- The cost saving was lost too: the gate open = billed for noise.

### Change 3: Silero VAD for the client gate (2026-11-03)

**What changed**
- New `test-ui/vad-silero.js`: **Silero VAD v5** (ONNX, about 2.3 MB) running in the browser with `onnxruntime-web` 1.20.1 (single-threaded wasm, both loaded from jsDelivr). It returns a speech probability per 32 ms frame (512 samples at 16 kHz), with frames carried across chunks.
- `test-ui/app.js` gate: same structure as before (pre-roll, hangover 900 ms, `speech_start`/`speech_end`, cost logic), but **"is this speech?" now comes from Silero** (max probability over each 100 ms chunk):
  - start: probability ≥ **0.6** for 2 chunks (≥ **0.85** for 3 chunks while the bot is talking, so its echo doesn't count)
  - keep speaking: probability ≥ **0.35**; below that counts as silence toward the hangover
- **Fallback:** if Silero can't load (offline) or fails at runtime, the old loudness gate is used automatically. The console shows `[vad] Silero VAD loaded` or `… using loudness VAD`, and every start/end line shows `p=…`.
- Loaded once when live mode starts (cached by the browser afterwards). Inference runs in a promise chain so chunks stay in order.
- Sarvam stays on **manual endpointing**: with Silero the gate is noise-robust, so our gate is the single turn decision.

**Why**
- The loudness gate couldn't tell noise from voice (previous result). Silero detects human speech, so the gate should close in a noisy room. That keeps the STT cost saving and stops noise fragments that trigger barge-in.

**Offline check** (Python onnxruntime, the same model file):
- Model I/O is `input [1,512]`, `state [2,1,128]`, `sr int64` → `output`, `stateN`, matching `vad-silero.js`.
- Silence 0.04, white noise 0.09, a 220 Hz tone 0.07.
- Speech mixed with background noise, per 100 ms chunk: noise-only chunks **0.01–0.20**, speech chunks **0.74–1.00** (one 0.17 dip at a word gap, covered by the 900 ms hangover).

**Not yet done (if noise still causes trouble):** smarter barge-in that ignores 1–2 syllable partials, and/or Sarvam's own VAD endpointing at 800 ms.

**Result:** pending live test.

**Live test result for Change 3** (session `c56fcc6c`, about 65 s, same slightly noisy room; comparison page; first sound measured from voice end)

| | **Ours** (Sarvam v4 + Silero gate) | Live · full | Live · gated |
|---|---|---|---|
| Total cost | **₹0.53** | ₹2.00 | ₹1.46 |
| ₹ per minute | **~₹0.49** | ~₹1.87 | ~₹1.37 |
| Mic audio sent (`sent_ratio`) | **0.135** | 1.01 | 0.137 |
| First sound per turn | 3.27 / 3.29 / 3.01 / 3.58 s | 4.75 / 2.73 / 5.31 (interrupted) / 1.39 (interrupted) / 4.84 s | 1.99 / 1.84 / 1.19 / 1.65 s |
| Transcription | **All 4 correct** (code-mixed, "blinds"/"curtains"/"M sand"/"P sand" right) | Noise → Spanish "¿Qué?", 2 turns interrupted | "M sand vs P sand" → **"Samsung vs pizza"**; "Siri, okay." |

- **Silero fixed the noise problem:** `sent_ratio` went from 0.999 (Change 2) to **0.135**, STT cost was only ₹0.07, and no self-cancelled replies.
- **Cost:** ours is about **74% cheaper than Live full** and about **64% cheaper than Live gated** in this noisy room. Live full got more expensive here (₹1.87/min) because noise produced extra turns, all re-billing context.
- **Accuracy:** Sarvam `saaras:v4` + keyterms + Silero was the most accurate of the three in noise.
- **Latency is the remaining gap:** ours is about 3.0–3.6 s from voice end vs Live gated 1.2–2.0 s. Breakdown: client hangover 0.9 s + STT final about 0.35 s + LLM first token about 1.3 s + TTS first audio about 0.8–1.0 s. It's slower than Change 1 (2.0–3.2 s) because with manual endpointing the turn always waits for the full 900 ms gate hangover.
- **Next:**
  1. Lower `hangoverMs` (900 → about 600–700): the old splits came from Sarvam's 600 ms VAD and the loudness gate, while Silero keeps speech through short pauses (prob ≥ 0.35).
  2. A faster TTS (the biggest fixed cost in the chain).

**Live test: second speaker (a slower, pause-heavy speaker), Tamil** (session `37b05254`, 104 s; ms from voice end)

| | **Ours** | Live · full | Live · gated |
|---|---|---|---|
| Total cost | **₹0.93** | ₹4.49 | ₹3.69 |
| ₹ per minute | **₹0.54** | ₹2.62 | ₹2.16 |
| Cost per turn (in order) | ₹0.05–0.21, **flat** | ₹0.19 → 0.25 → 0.31 → 0.73 → 0.59 → 0.81 → 0.72 → **0.88** | ₹0.18 → 0.28 → … → **0.74** |
| First sound (answered turns) | 3.1–3.6 s | 0.7–1.9 s (one 7.7 s, one 4.6 s) | **0.6–1.2 s** |
| `sent_ratio` | 0.275 | 0.99 | 0.26 |

- **Live's cost grows every turn** because it re-bills the whole conversation (input 1,515 → 2,699 tokens). After about 1.7 minutes it costs **₹2.2–2.6/min, 4–5× ours**. Ours stays flat because each turn sends only text history to Flash-Lite (cheap) and pays per second of STT.
- **Pauses split turns in all three pipelines** at the same places (e.g. "M sand யாரும் இங்க நல்லா விப்பாங்க… எனக்கு வந்துட்டு ஒரு" / "ரெண்டு மூட்டை வேணும்…"). The speaker paused for more than about 1 s mid-request, so this isn't specific to our gate. **Decision: keep `hangoverMs` = 900** (the user's call, for slower speakers). The idea of lowering it to 600–700 is dropped.
- Interrupted turns (4 of 9 for ours) are the split fragments being superseded by the next part, which is expected with this speaking style. Live had 3 interruptions each.
- Fillers ("ம்." / "Mhm" / "No") got a reply in all three.
- Latency gap unchanged: ours about 3.1–3.6 s vs Live gated about 1 s. **Next: faster TTS.**

# Gemini STT → Flash-Lite → Flash-Lite TTS (Live-like voice, no Live model)

A cascaded voice agent that tries to feel like Gemini Live without using a Live
model for the conversation. Every stage streams and the stages overlap.

| Stage | Model | How |
|---|---|---|
| STT (live mode) | `gemini-3.5-transcribe-live` | Live API WebSocket, server VAD, interim + final transcripts |
| STT (mic button) | `gemini-3.5-transcribe` | Interactions API, whole clip (webm/opus) |
| LLM | `gemini-3.5-flash-lite` | Interactions API, `stream=True`, `thinking_level=minimal` |
| TTS | `gemini-3.8-flash-lite-tts` | Interactions API, `stream=True`, raw PCM 24 kHz, one call per sentence |

## Files
- `config.py`: model names, system prompts, Gemini client (reads `GOOGLE_API_KEY` from `.env`)
- `stt.py`: clip transcription and live session connect
- `llm.py`: streaming reply plus history step helpers
- `tts.py`: streaming PCM, and a WAV helper for the speaker icon
- `pipeline.py`: the live loop (`WS /live`)
- `main.py`: FastAPI routes; it also serves `../../test-ui` at `/`

## Endpoints
- `POST /api/transcribe`: multipart `audio` → `{text}`. Used by the mic button.
- `POST /api/chat`: `{messages:[{role,text}]}` → SSE `data: {"text": ...}` … `data: [DONE]`
- `POST /api/tts`: `{text}` → `audio/wav`. Used by the speaker icon.
- `WS /live`: the full live pipeline (protocol below)

### `/live` protocol
- Browser → server:
  - binary frames: PCM16 mono 16 kHz, about 100 ms each
  - text: `{"type":"mute"}` / `{"type":"unmute"}`
- Server → browser:
  - binary frames: PCM16 mono 24 kHz TTS audio
  - text: `interim`, `final` (transcripts), `bot_start`, `llm_delta`, `bot_end`, `interrupted`, `error`

## Live flow
1. The browser AudioWorklet downsamples the mic to 16 kHz PCM and streams it over the WS.
2. Each chunk is forwarded to the `transcribe-live` session. Interim text is shown live, and a final transcript arrives when server VAD detects a pause.
3. Each final transcript starts a turn. Flash-Lite streams tokens, which go to the UI as `llm_delta`.
4. **Early first chunk:** the first piece of each reply goes to TTS as soon as it hits a `, ; :` (after at least 3 words) or reaches 6 words, so speech starts almost with the first LLM tokens. Tune this with `_FIRST_MIN_WORDS` / `_FIRST_MAX_WORDS` in `pipeline.py`.
   After that, tokens are split into sentences (`. ! ? ।` or newline, at least 12 characters). Each sentence starts its own TTS stream right away, so they synthesize in parallel. A single player task sends the audio in sentence order, so speech starts after the first sentence instead of the full reply.
5. **Barge-in:** any interim or final transcript while a turn is running cancels the LLM and all TTS tasks, and the server sends `interrupted`. The browser also stops its buffered audio as soon as it gets an interim transcript.
6. Server-side history keeps user and bot turns, including partial replies that were cut off.

## Run
```bash
cd live-recreation/Gemini-tran-lite-lite
pip install -r requirements.txt
# .env  ->  GOOGLE_API_KEY=...
uvicorn main:app --reload --port 8000
```
Open http://localhost:8000. Microphone access needs `localhost` or https.

## UI (test-ui/)
- **Mic button:** records until pressed again, then calls `/api/transcribe`. The text fills the input box; you press send. The reply streams as text, and the speaker icon reads it aloud.
- **Live button:** switches to the live bar (`+`, orb, mute, `X`). It shows your speech in real time and the bot reply as it streams, plays the reply automatically, and you can interrupt by speaking.

## Timing logs
The server logs `[timing]` lines per turn, measured in ms from the final transcript: `llm first token`, `tts #n sent`, `tts #n first audio`, `FIRST AUDIO SENT TO BROWSER`, `llm done`, `all audio sent`. It also logs `stt finalize`, the time between the last interim and the final transcript, which is how long VAD waits after you stop speaking.
The browser console logs `[timing] first sound X ms after final transcript`.

## Known limits / tuning
- The `transcribe-live` session lasts up to 10 minutes. After that you get an STT error; press X and start again (no auto-reconnect yet).
- Echo: browser `echoCancellation` is on. Without headphones, speaker audio could still trigger barge-in.
- Barge-in triggers on any interim text, so noise may cut the bot off. If it's too sensitive, require a minimum interim length in `pipeline._stt_loop`.
- To start speaking sooner, lower `_MIN_CHUNK` in `pipeline.py`. Raise it if you want fewer TTS calls.
- The voice is set with `TTS_VOICE` in `.env` (default `Kore`).

---

## Change log

### Change 1: Early first TTS chunk + timing logs (2026-11-02)

**What changed**
- `pipeline.py`: the first piece of each reply goes to TTS as soon as it reaches a `, ; :` (at least 3 words) or 6 words, instead of waiting for the first full sentence. Later text still goes sentence by sentence (`split_first_chunk`, `_FIRST_MIN_WORDS`, `_FIRST_MAX_WORDS`).
- `pipeline.py`: added `[timing]` logs per turn (STT finalize, LLM first token, TTS sent / first audio per chunk, first audio to browser, LLM done, all audio sent).
- `test-ui/app.js`: the browser console logs `first sound X ms after final transcript`.

**Why**
- Speech felt like it only started after the whole answer was generated. Replies are short (1-3 sentences), so waiting for the first full sentence was close to waiting for everything.
- We needed real numbers to find which stage (STT / LLM / TTS) is slow, instead of guessing.

**Result** (2 live turns; ms measured from the final transcript)

| Stage | Turn 1 ("Hello there! How can I help you today?") | Turn 2 (M sand vs P sand) |
|---|---|---|
| STT finalize (after last interim) | 379 | 365 |
| LLM first token | 6,485 | 4,313 |
| TTS #1 sent | 6,504 | 4,335 |
| LLM done | 8,382 | 6,240 |
| TTS #1 first audio = first audio to browser | 12,048 | 9,117 |
| TTS #2 first audio | 12,929 | 11,006 |
| All audio sent | 15,036 | 13,800 |

**Findings**
- Early chunking works: TTS #1 is sent about 20 ms after the LLM's first token.
- STT is fine (about 370 ms to finalize).
- LLM first token takes 4.3-6.5 s, far above the expected ~0.5 s. Text also arrives in large lumps (a whole sentence or clause, then the rest about 2 s later), not word by word.
- TTS takes 4.5-5.5 s to first audio per call, even for very short text ("Hello there!" took 5.5 s). This looks like a fixed overhead per call.
- Total time to first sound is about 9-12 s, versus under 1 s for Live models. **The bottleneck is the LLM and TTS calls themselves, not the pipeline logic.**
- There are no "before" numbers: timing logs were added in this same change.

**Next idea (not done yet):** benchmark the LLM (Interactions API vs `generate_content_stream`, 3.5 vs 3.1 Flash-Lite, thinking settings) and TTS (stream vs non-stream) on their own. If Gemini TTS stays around 5 s, try another TTS provider in a separate folder.

### Change 2: Token usage + INR cost log (2026-11-02)

**What changed**
- New `usage.py`: a price table (USD per 1M tokens, Standard paid tier, from Google's pricing page on 2026-11-02), cost in INR using a fixed `USD_INR` from `.env` (default 88), and `write_log()`, which appends one JSON line to `logs/usage.log`.
- `llm.py`, `tts.py`, `stt.py`: each call accepts an optional `usage` dict, filled from the API's `usage` (in, out, thought, total tokens) when the call completes.
- `pipeline.py`: writes one `live_turn` record per bot turn and one `live_session` record when live mode ends.
- `main.py`: `/api/transcribe`, `/api/chat` and `/api/tts` each write a record (`mic_transcribe`, `chat`, `tts`).

**Why**
- To compare runs (and later other providers) on latency, token use and real cost, with every test recorded and timestamped.

**Prices used** (USD per 1M tokens)

| Model | Input | Output |
|---|---|---|
| gemini-3.5-flash-lite | 0.30 | 2.50 (thinking tokens billed as output) |
| gemini-3.5-transcribe | 2.00 (audio) | 12.00 |
| gemini-3.5-transcribe-live | $0.005/min (audio) | $0.004/min |
| gemini-3.8-flash-lite-tts | 0.50 (text) | 6.00 (audio). Doubles to 1.00 / 12.00 from 2027-01-01, so update `PRICES` then. |

**Log record types** (one JSON object per line; every line has `ts`, `provider`, `usd_inr`)
- `live_turn`: session, turn, status (`ok` / `interrupted` / `error`), user_text, reply_text, `ms` {stt_finalize, llm_first_token, tts_first_sent, first_audio, llm_done, all_audio_sent}, `tokens` {llm, tts (summed over all sentence calls)}, tts_calls, `cost_inr` {llm, tts, total}
- `live_session`: duration_s, turns, models, `stt` {audio_min, usage_reported}, summed tokens, `cost_inr` {stt, turns, total}, avg_first_audio_ms
- `mic_transcribe` / `chat` / `tts`: model, ms, tokens, cost_inr

**Notes**
- Live STT cost is calculated from the minutes of mic audio sent (muted time isn't counted). Any token counts the live session reports are stored raw in `usage_reported` and not used for cost.
- Interrupted calls may never report usage. Their tokens show as `{}` and their cost as 0, so the real cost is slightly higher.
- `USD_INR` is fixed. Set it in `.env` (e.g. `USD_INR=88`).

**Result:** no test run yet.

### Change 3: Moved to `live-recreation/` (2026-11-02)
- All files moved up from `live-recreation/Gemini-tran-lite-lite/` to `live-recreation/`. Paths in earlier sections of this README that mention `Gemini-tran-lite-lite` now mean `live-recreation/`.
- `config.py`: `UI_DIR` changed from `BASE_DIR.parent.parent / "test-ui"` to `BASE_DIR.parent / "test-ui"`.
- Run now:
  ```
  cd live-recreation
  uvicorn main:app --reload --port 8000
  ```

### Change 4: `test-ui/` moved inside `live-recreation/` (2026-11-02)
- `config.py`: `UI_DIR` is now `BASE_DIR / "test-ui"`. Paths in earlier sections that mention the root `test-ui/` now mean `live-recreation/test-ui/`.

### Change 5: Gemini speed benchmark (2026-11-02)

**What changed**
- New `bench_gemini.py`: times Flash-Lite (LLM) and Flash-Lite TTS on their own, outside the app, with different call methods. It runs 3 times per case, prints a median table, and logs each run to `logs/usage.log` (`"type": "bench"`).
- Run with: `python bench_gemini.py [runs]`

**Why**
- In live tests the LLM first token (4–6 s) and TTS first audio (4–5 s) were about 10× slower than expected, and thinking was not the cause (0 thought tokens). We needed to know whether the slowness comes from how we call Gemini or from the models themselves.

**Result** (3 runs each; "first" = time to first text or audio chunk; the LLM prompt asks for a 2-sentence answer)

| Case | First (median ms) | First (all runs) | Total (median ms) |
|---|---|---|---|
| LLM 3.5 Flash-Lite, **Interactions API (current app)** | **5,068** | 5167, 4351, 5068 | 6,869 |
| LLM 3.5 Flash-Lite, Interactions + priority | 4,738 | 4738, 4738, 4575 | 6,588 |
| LLM 3.5 Flash-Lite, **generate_content_stream** | **1,332** | 1699, 1332, 983 | 1,450 |
| LLM 3.5 Flash-Lite, generate_content_stream + priority | 1,116 | 1116, 1137, 1015 | 1,290 |
| LLM 3.1 Flash-Lite, Interactions | 4,760 | 4760, 4657, 4761 | 6,514 |
| LLM 3.1 Flash-Lite, generate_content_stream | 1,145 | 1898, 1018, 1145 | 1,146 |
| TTS short text, **Interactions stream (current app)** | **4,648** | 4520, 4951, 4648 | 6,712 |
| TTS long text, Interactions stream | 4,962 | 4962, 4337, 5552 | 8,233 |
| TTS short text, Interactions non-stream | 5,224 | 5224, 5180, 5403 | 5,224 |
| TTS short text, **generate_content_stream** | **943** | 1049, 943, 920 | 1,279 |

**Findings**
- **The Interactions API adds about 3.5–4 s per call**, for both the LLM and TTS. The models themselves are fast.
- Switching to `generate_content_stream`:
  - LLM first token goes from about 5.0 s to **about 1.1–1.3 s**.
  - TTS first audio goes from about 4.6 s to **about 0.95 s**.
- Priority tier saves only about 0.2 s on the LLM and costs about 1.8× as much, so it's not worth it for now.
- 3.1 Flash-Lite is about the same speed as 3.5 Flash-Lite.
- LLM text still arrives in 3–4 large chunks, not word by word, with both APIs.
- Estimated first sound after switching the app to `generate_content_stream`: about 0.3 s (STT) + 1.2 s (LLM) + 1.0 s (TTS) ≈ **2.5 s, down from about 9.5 s**.

**Next:** switch `llm.py` and `tts.py` to `client.aio.models.generate_content_stream`, keeping usage logging via `usage_metadata`, then re-test live.

### Change 6: Switched LLM, TTS and clip STT to `generate_content` (2026-11-02)

**What changed**
- `llm.py`: `client.aio.models.generate_content_stream` with `ThinkingConfig(thinking_level="MINIMAL")`. History is now `{"role": "user"|"model", "parts": [{"text": ...}]}`.
- `tts.py`: `generate_content_stream` with `response_modalities=["AUDIO"]` and `speech_config` (voice `TTS_VOICE`). Audio comes from `inline_data` parts (PCM16 24 kHz).
- `stt.py` (mic button): `generate_content` with the audio as `Part.from_bytes`. The text comes back in `audio_transcription` parts, not text parts.
- `usage.py`: new `usage_of_gc()` reads `usage_metadata` (prompt / candidates / thoughts / total tokens). Cost and log format are unchanged.
- Live STT (`transcribe-live`) is unchanged; it already uses the Live API WebSocket.

**Why**
- Benchmark (Change 5): the Interactions API added about 3.5–4 s to every call.

**Smoke test** (single calls, outside the app)
- LLM with 2-turn history: correct answer ("Your name is Sam."), 1,752 ms total, usage reported.
- TTS: audio returned, 1,359 ms total, usage reported.
- Clip STT: an exact transcript of a TTS-generated WAV, 2,645 ms.

**Result:** live re-test pending.

**Live re-test result for Change 6** (2026-11-02, session `3cfc0b6f`, 61 s, 2 turns; ms from the final transcript)

| Stage | Turn 1 ("Hello, hi.") | Turn 2 (M sand vs P sand) | Before (Change 2 avg) |
|---|---|---|---|
| STT finalize | 742 | 393 | ~330 |
| LLM first token | **1,521** | **1,443** | ~4,770 |
| TTS #1 sent → first audio | 1,539 | 1,231 | ~4,700 |
| **First sound** | **3,087** | **2,772** | **~9,500** |
| All audio sent | 3,573 | 4,499 | ~14,900 |
| Cost | ₹0.047 | ₹0.251 | |

- Average first sound: **2,929 ms (about 3.2× faster than before)**. The user reported it "feels really fast".
- Session cost: ₹1.17 for 61 s (STT ₹0.87, turns ₹0.30), **about ₹1.15/min**. STT live is still about 75% of the cost.
- The LLM still delivers its text in a few large chunks (turn 1: first token at 1,521 ms, done at 1,550 ms).
- What remains is the LLM first token (about 1.5 s) plus TTS first audio (about 1.2–1.5 s). Native Live is still under 1 s.

### Change 7: Per-message language auto-detect (2026-11-02)

**What changed**
- `config.py` `LIVE_SYSTEM`: the bot replies in the language of the user's **latest** message, even if earlier turns were in another language. It writes in that language's **native script** (e.g. தமிழ், हिंदी) even when the transcript comes in English letters, and keeps common English words (brand names, technical terms) as they are.
- `config.py` `CHAT_SYSTEM`: the bot replies in the language of the latest message.
- STT is unchanged: `language_codes=[]`, which means auto-detect per utterance.

**Why**
- In testing, Tamil speech was transcribed in English letters ("Coimbatore la curtain shops la…") and the bot replied the same way. TTS may read romanized Tamil with an English accent. Native script should make it pronounce Tamil properly, and checking only the latest message lets the user switch languages mid-conversation.

**Result:** pending live test.

**Live test result for Change 7** (session of 28 s, 2 turns)
- Tamil question → Tamil reply in native script ("Blinds அப்படின்றது உங்கள் ஜன்னல் வழியா…"). English terms like "Blinds" were kept. The user rated the voice "perfectly fine".
- First sound 2,643 ms (LLM first token 1,432 ms).
- Turn 1 was interrupted before the LLM answered (the user kept talking after a pause), which is expected barge-in behaviour.
- Cost: ₹0.64 for 28 s (STT ₹0.40, turn ₹0.24), about ₹1.37/min.

### Change 8: Client VAD gate, sending mic audio only while the user speaks (2026-11-02)

**What changed**
- `test-ui/app.js`: a loudness-based voice detector in the browser, measured per 100 ms chunk in dB above an adaptive noise floor.
  - **Start:** 2 loud chunks in a row (12 dB above the floor; 22 dB while the bot is talking, so its echo doesn't trigger barge-in) → send `speech_start`, plus about 500 ms of buffered audio (pre-roll) so the first word isn't cut.
  - **While speaking:** stream every chunk.
  - **End:** 600 ms below floor + 7 dB → send `speech_end` and stop streaming.
  - All thresholds are in the `VAD` object at the top of that section.
  - The orb turns **blue** while audio is being sent to STT.
- `pipeline.py`: `speech_end` (and `mute`) → `audio_stream_end` to STT, the "hybrid" VAD mode in Google's docs, which finalizes the turn immediately. The STT connection **stays open**; only the audio stream turns on and off.
- New log fields in `live_session.stt`: `vad_gate`, `segments` (number of speech segments), `sent_ratio` (share of the open-mic time actually sent). There is also a new timing log line: `stt final: X ms after client speech_end`.

**Why**
- STT live was about 65–75% of the cost, because it billed every second the mic was open, including silence and the bot talking. Expected: STT cost drops to about the share of time the user actually speaks (about 30–40%), giving a total of about ₹0.6–0.7/min, roughly 40% cheaper than native Live.
- Two filters: our gate only decides *when to stream*; Gemini's own VAD and transcription still run on whatever we send. If noise slips through, Gemini usually returns no transcript, so there's no reply, only a few seconds billed.
- Latency should not increase: the pre-roll covers the start, and `audio_stream_end` may finalize faster than server VAD alone (previously 250–750 ms).

**Risks to watch in testing**
- Soft speech below the threshold is never sent, so the bot won't respond → lower `startDb`.
- A pause longer than 600 ms mid-sentence splits the turn → raise `hangoverMs`.
- Not yet confirmed: whether STT accepts audio again after `audio_stream_end` (expected yes).
- Noisy room → consider Silero VAD instead of loudness.

#### Billing note: does an open but idle Live connection cost money?
From Google's pricing page (ai.google.dev/gemini-api/docs/pricing, checked 2026-11-02):
- Live models (`transcribe-live` and `3.8-live`) are billed **per token**. The per-minute prices are only **estimates**, based on about 25 audio tokens per second for input (plus about 175 text tokens per minute of transcript output for transcribe-live, giving a blended ~$0.009/min).
- **No charge for connection time** is listed anywhere.
- **Idle sessions are not mentioned at all**, neither "free" nor "charged".
- **So:** billing is per token, and no audio sent means no audio tokens, so an idle open connection *should* cost ₹0. That is a strong inference, but Google doesn't state it explicitly.
- For native Live (`3.8-live`), the conversation context may also be re-billed each turn; the pricing page doesn't say. Transcribe-live has no conversation context, so this doesn't apply to our STT.
- **To confirm:** compare our logged `audio_min` with the actual charge in Google Cloud Console → Billing (filter by the transcribe-live SKU and date). If they match, idle connection time is free.

**Result:** pending live test.

**First live test of Change 8: the gate did not close** (sessions `8ef0da43`, `7a9e454b`)
- `8ef0da43`: `segments: 0`, `sent_ratio: 1.0`. The browser was running the old cached app.js.
- `7a9e454b` (after a hard refresh): `segments: 1`, `sent_ratio: 1.0`. The gate opened once and never sent `speech_end`, so everything was still streamed (STT ₹1.44 for 101 s). Transcription kept working only because Gemini's server VAD still handled turns.
- Cause: "silence" meant below `floor + 7 dB`, with the floor frozen at the start of speech. Real mic noise and the bot's echo stayed above that, so the gate never saw silence.
- Latency was unaffected: first sound 2.3–3.3 s (avg 2,451 ms in `8ef0da43`).

### Change 8.1: Fix the gate not closing (2026-11-02)
- "Still speaking" now has to beat **both** `floor + keepDb` (or `floor + bargeDb` while the bot is talking, so its echo doesn't hold the gate open) **and** `segment peak − 20 dB` (`peakDropDb`). Silence is now judged relative to the user's own speech level.
- Safety: force `speech_end` after `maxSegmentMs` = 30 s.
- Browser console debug lines: `[vad] start …` / `[vad] end …` with db, thresholds, peak, floor and segment length, for tuning.

**Result:** pending live test.

**Live test result for Change 8.1: the gate works ✅** (session `6756af6b`, 77.9 s, 5 turns, Tamil + English)

| Metric | Value |
|---|---|
| `segments` | 7 (gate opened and closed for each utterance) |
| `sent_ratio` | **0.263**: only 26% of the open-mic time was sent to STT |
| STT audio billed | 0.34 min (out of 1.30 min open) |
| STT `final` after client `speech_end` | 323–421 ms |
| First sound per turn | 2,147 / 2,647 / 2,102 / 2,436 / 2,488 ms, **avg 2,364 ms** (best so far) |
| Cost | STT ₹0.29 + turns ₹0.77 = **₹1.07 → ₹0.82/min** |

Cost comparison for this same session (Live = estimate from Google's rates; bot speech about 48 s from TTS tokens at 25 tokens/s; Live context re-billing not included):

| | Mic in | Bot out | Total | ₹/min |
|---|---|---|---|---|
| Ours, no gate (as before) | ₹1.10 | ₹0.77 | ₹1.87 | ₹1.44 |
| **Ours, with gate** | **₹0.29** | ₹0.77 | **₹1.07** | **₹0.82** |
| Native Live, no gate | ₹0.62 | ₹1.36 | ₹1.98 | ₹1.52 |
| Native Live, with the same gate | ₹0.16 | ₹1.36 | ₹1.52 | ₹1.17 |

- The gate cut STT cost by about 74%. The pipeline is now about **46% cheaper than native Live as usually used** (no gate), and about **30% cheaper even if Live used the same gate**.
- The user noticed no detection problems or added lag.
- Issue seen: turn 2 ("எந்த சவுண்ட் வந்து நான்") was a sentence cut by a mid-sentence pause (600 ms `hangoverMs`). The bot replied "your question wasn't complete", then the turn was interrupted by the rest of the sentence. Consider `hangoverMs` 800–900 ms if this happens often; it would add about 0.2–0.3 s to every turn.

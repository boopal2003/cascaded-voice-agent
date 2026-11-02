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

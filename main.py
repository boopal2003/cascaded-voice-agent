import json
import logging
import time

from fastapi import FastAPI, File, UploadFile, WebSocket
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from config import CHAT_SYSTEM, STT_MODEL, UI_DIR, stack_from, stack_options
from llm import model_step, stream_reply, user_step
from pipeline import handle_live
from stt import transcribe_clip
from tts import speech_wav
from usage import cost_inr, log_name, write_log

logging.basicConfig(level=logging.INFO)
app = FastAPI(title="Live-like voice agent (STT -> LLM -> TTS)")


class Message(BaseModel):
    role: str  # "user" | "bot"
    text: str


class ChatRequest(BaseModel):
    messages: list[Message]
    llm: str | None = None  # option id from the UI dropdown; None -> .env default


class TTSRequest(BaseModel):
    text: str
    tts: str | None = None
    voice: str | None = None


def _ms(t0: float) -> int:
    return int((time.perf_counter() - t0) * 1000)


@app.get("/api/options")
async def options():
    """Model choices for the UI dropdowns (providers without an API key in .env are disabled)."""
    return stack_options()


@app.post("/api/transcribe")
async def transcribe(audio: UploadFile = File(...)):
    t0, usage = time.perf_counter(), {}
    data = await audio.read()
    text = await transcribe_clip(data, audio.content_type or "audio/webm", usage)
    write_log({"type": "mic_transcribe", "model": STT_MODEL, "audio_bytes": len(data),
               "text": text, "ms": {"total": _ms(t0)}, "tokens": usage,
               "cost_inr": {"total": cost_inr(STT_MODEL, usage)}})
    return {"text": text}


@app.post("/api/chat")
async def chat(req: ChatRequest):
    history = [user_step(m.text) if m.role == "user" else model_step(m.text) for m in req.messages]
    stack = stack_from({"llm": req.llm})

    async def sse():
        t0, usage, reply, first, status = time.perf_counter(), {}, "", None, "ok"
        try:
            async for delta in stream_reply(history, CHAT_SYSTEM, usage, stack):
                if first is None:
                    first = _ms(t0)
                reply += delta
                yield f"data: {json.dumps({'text': delta})}\n\n"
        except Exception as e:
            status = f"error: {e}"
            yield f"data: {json.dumps({'error': str(e)})}\n\n"
        yield "data: [DONE]\n\n"
        write_log({"type": "chat", "model": stack.llm_model, "status": status,
                   "user_text": req.messages[-1].text if req.messages else "", "reply_text": reply,
                   "ms": {"llm_first_token": first, "total": _ms(t0)}, "tokens": usage,
                   "cost_inr": {"total": cost_inr(stack.llm_model, usage)}}, log_name(stack))

    return StreamingResponse(sse(), media_type="text/event-stream")


@app.post("/api/tts")
async def tts(req: TTSRequest):
    t0, usage = time.perf_counter(), {}
    stack = stack_from({"tts": req.tts, "voice": req.voice})
    wav = await speech_wav(req.text, usage, stack)
    write_log({"type": "tts", "model": stack.tts_model, "voice": stack.tts_voice, "text_chars": len(req.text),
               "ms": {"total": _ms(t0)}, "tokens": usage,
               "cost_inr": {"total": cost_inr(stack.tts_model, usage)}}, log_name(stack))
    return Response(wav, media_type="audio/wav")


@app.websocket("/live")
async def live(ws: WebSocket):
    await handle_live(ws)


@app.get("/comparision")
async def comparision():
    """Split-screen test page: ours vs native Live (enable COMPARE_LIVE_* in .env)."""
    return FileResponse(UI_DIR / "comparision.html")


# Serve the test UI at /
app.mount("/", StaticFiles(directory=UI_DIR, html=True), name="ui")

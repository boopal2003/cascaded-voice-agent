import os
from pathlib import Path

from dotenv import load_dotenv
from google import genai

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

# Models
STT_MODEL = "gemini-3.5-transcribe"            # mic button (REST, whole clip)
STT_LIVE_MODEL = "gemini-3.5-transcribe-live"  # live mode (WebSocket streaming)
LLM_MODEL = "gemini-3.5-flash-lite"
TTS_MODEL = "gemini-3.8-flash-lite-tts"

TTS_VOICE = os.getenv("TTS_VOICE", "Kore")
TTS_SAMPLE_RATE = 24000
STT_SAMPLE_RATE = 16000

# test-ui lives at the repo root
UI_DIR = BASE_DIR / "test-ui"

CHAT_SYSTEM = (
    "You are Voice Assistant, a helpful, friendly assistant. "
    "Answer clearly and concisely. Use short markdown lists when useful."
)

LIVE_SYSTEM = (
    "You are Voice Assistant in a real-time voice conversation. "
    "Your reply is spoken aloud, so: keep it short (1-3 sentences unless asked for more), "
    "conversational and natural. Never use markdown, bullet points, emojis or symbols. "
    "Reply in the same language the user speaks."
)

client = genai.Client(api_key=os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY"))

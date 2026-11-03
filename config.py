import os
from pathlib import Path

from dotenv import load_dotenv
from google import genai

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

# Models
STT_MODEL = "gemini-3.5-transcribe"            # mic button (REST, whole clip)
# Live mode STT provider: "gemini" (approach 1) | "sarvam" (approach 2)
STT_PROVIDER = os.getenv("STT_PROVIDER", "gemini").lower()
SARVAM_API_KEY = os.getenv("SARVAM_API_KEY")
SARVAM_STT_MODEL = os.getenv("SARVAM_STT_MODEL", "saaras:v4")  # saaras:v4 | saaras:v3-realtime
SARVAM_STT_MODE = os.getenv("SARVAM_STT_MODE", "codemix")  # transcribe | codemix | translit | verbatim
# domain words to bias recognition (saaras:v4 only), comma-separated, up to 50
SARVAM_KEYTERMS = [t.strip() for t in os.getenv(
    "SARVAM_KEYTERMS", "blinds,curtains,wallpaper,M sand,P sand,Coimbatore").split(",") if t.strip()]
STT_LIVE_MODEL = SARVAM_STT_MODEL if STT_PROVIDER == "sarvam" else "gemini-3.5-transcribe-live"
# LLM provider: "gemini" (approaches 1-3) | "groq" | "cerebras" (approach 4, OpenAI-compatible APIs)
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "gemini").lower()
_LLM_DEFAULTS = {"gemini": "gemini-3.5-flash-lite", "groq": "qwen/qwen3.8-27b", "cerebras": "qwen-3.8-27b"}
LLM_MODEL = os.getenv("LLM_MODEL") or _LLM_DEFAULTS[LLM_PROVIDER]
LLM_API_BASE = {"groq": "https://api.groq.com/openai/v1", "cerebras": "https://api.cerebras.ai/v1"}.get(LLM_PROVIDER)
LLM_API_KEY = os.getenv(f"{LLM_PROVIDER.upper()}_API_KEY")
# Groq / Cerebras: "none" turns Qwen's thinking off (on by default = ~2 s more); gpt-oss can't go below "low"
LLM_REASONING_EFFORT = os.getenv("LLM_REASONING_EFFORT") or ("low" if "gpt-oss" in LLM_MODEL else "none")
# TTS provider: "gemini" (gemini-3.8-flash-lite-tts) | "sarvam" (Bulbul, approach 3)
TTS_PROVIDER = os.getenv("TTS_PROVIDER", "gemini").lower()
SARVAM_TTS_MODEL = os.getenv("SARVAM_TTS_MODEL", "bulbul:v4-flash")
# one female voice for every language (no female Tamil voice exists in bulbul:v4-flash; accented but OK)
SARVAM_TTS_SPEAKER = os.getenv("SARVAM_TTS_SPEAKER", "ritu_hi_conversation")
# ₹ per 1,000 characters (bulbul:v4-flash pay-as-you-go: ₹1.00, half-price promo until 2026-11-12, then ~₹2.00)
SARVAM_TTS_INR_PER_1K_CHARS = float(os.getenv("SARVAM_TTS_INR_PER_1K_CHARS", "1.0"))
TTS_MODEL = SARVAM_TTS_MODEL if TTS_PROVIDER == "sarvam" else "gemini-3.8-flash-lite-tts"
LIVE_MODEL = "gemini-3.8-live"  # comparison page only

# Comparison page (/comparision) only: run native Live side by side (muted). Off unless "true".
COMPARE_LIVE_FULL = os.getenv("COMPARE_LIVE_FULL", "false").lower() == "true"    # gets all mic audio
COMPARE_LIVE_GATED = os.getenv("COMPARE_LIVE_GATED", "false").lower() == "true"  # gets gated audio only

TTS_VOICE = os.getenv("TTS_VOICE", "Kore")
TTS_SAMPLE_RATE = 24000
STT_SAMPLE_RATE = 16000

# test-ui lives at the repo root
UI_DIR = BASE_DIR / "test-ui"

CHAT_SYSTEM = (
    "You are Voice Assistant, a helpful, friendly assistant. "
    "Answer clearly and concisely. Use short markdown lists when useful. "
    "Always reply in the language of the user's latest message."
)

LIVE_SYSTEM = (
    "You are Voice Assistant in a real-time voice conversation. "
    "Your reply is spoken aloud, so: keep it short (1-3 sentences unless asked for more), "
    "conversational and natural. Never use markdown, bullet points, emojis or symbols. "
    "Language: detect the language of the user's LATEST message only and reply in that language, "
    "even if earlier messages were in another language. Write the reply in that language's "
    "native script (e.g. Tamil in தமிழ், Hindi in हिंदी), even if the transcript is written in "
    "English letters, so it is pronounced correctly. Keep common English words (brand names, "
    "technical terms) as they are."
)

client = genai.Client(api_key=os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY"))

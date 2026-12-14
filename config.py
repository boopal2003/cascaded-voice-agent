import os
from pathlib import Path

from dotenv import load_dotenv
from google import genai

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

# Models: these .env values are the DEFAULT stack; the UI dropdowns can pick another per session (see bottom)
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


# ---------- model stack chosen per live session (UI dropdowns); .env above = the default selection ----------
from dataclasses import dataclass, replace  # noqa: E402

LLM_API_BASES = {"groq": "https://api.groq.com/openai/v1", "cerebras": "https://api.cerebras.ai/v1"}
_KEYS = {"gemini": os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY"), "sarvam": SARVAM_API_KEY,
         "groq": os.getenv("GROQ_API_KEY"), "cerebras": os.getenv("CEREBRAS_API_KEY")}


def api_key(provider: str) -> str | None:
    return _KEYS.get(provider)


# id = "provider:model" (model may itself contain ":" or "/")
STT_OPTIONS = [("sarvam:saaras:v4", "Sarvam saaras:v4"),
               ("sarvam:saaras:v3-realtime", "Sarvam saaras:v3-realtime"),
               ("gemini:gemini-3.5-transcribe-live", "Gemini 3.5 transcribe-live")]
LLM_OPTIONS = [("gemini:gemini-3.5-flash-lite", "Gemini 3.5 Flash-Lite"),
               ("groq:qwen/qwen3.8-27b", "Groq · Qwen 3.8 27B"),
               ("groq:openai/gpt-oss-120b", "Groq · gpt-oss-120b"),
               ("groq:openai/gpt-oss-20b", "Groq · gpt-oss-20b"),
               ("cerebras:qwen-3.8-27b", "Cerebras · Qwen 3.8 27B"),
               ("cerebras:gpt-oss-120b", "Cerebras · gpt-oss-120b")]
TTS_OPTIONS = [("sarvam:bulbul:v4-flash", "Sarvam Bulbul v4-flash"),
               ("gemini:gemini-3.8-flash-lite-tts", "Gemini 3.8 Flash-Lite TTS")]
VOICES = {
    # bulbul:v4-flash: the only Tamil voices are male; the female ones speak Tamil with an accent
    "sarvam": ["ritu_hi_conversation", "simran_en_conversation", "aravind_ta_ads", "aravind_ta_suspense",
               "gokul_ta_narration", "vijay_ta_narration"],
    "gemini": ["Kore", "Puck", "Charon", "Aoede", "Leda", "Zephyr"],
}
PRESETS = [
    ("1c", "1c · all Gemini", "gemini:gemini-3.5-transcribe-live", "gemini:gemini-3.5-flash-lite",
     "gemini:gemini-3.8-flash-lite-tts"),
    ("2", "2 · Sarvam STT + Gemini", "sarvam:saaras:v4", "gemini:gemini-3.5-flash-lite",
     "gemini:gemini-3.8-flash-lite-tts"),
    ("3", "3 · Sarvam + Flash-Lite + Bulbul", "sarvam:saaras:v4", "gemini:gemini-3.5-flash-lite",
     "sarvam:bulbul:v4-flash"),
    ("4", "4 · Sarvam + Groq + Bulbul", "sarvam:saaras:v4", "groq:qwen/qwen3.8-27b", "sarvam:bulbul:v4-flash"),
]


@dataclass(frozen=True)
class Stack:
    stt_provider: str
    stt_model: str
    llm_provider: str
    llm_model: str
    tts_provider: str
    tts_model: str
    tts_voice: str

    @property
    def llm_reasoning(self) -> str | None:
        # Groq / Cerebras: "none" turns Qwen's thinking off; gpt-oss can't go below "low"
        if self.llm_provider == "gemini":
            return None
        return os.getenv("LLM_REASONING_EFFORT") or ("low" if "gpt-oss" in self.llm_model else "none")

    def ids(self) -> dict:
        return {"stt": f"{self.stt_provider}:{self.stt_model}", "llm": f"{self.llm_provider}:{self.llm_model}",
                "tts": f"{self.tts_provider}:{self.tts_model}", "voice": self.tts_voice}


DEFAULT_STACK = Stack(STT_PROVIDER, STT_LIVE_MODEL, LLM_PROVIDER, LLM_MODEL, TTS_PROVIDER, TTS_MODEL,
                      SARVAM_TTS_SPEAKER if TTS_PROVIDER == "sarvam" else TTS_VOICE)


def _split(option_id: str, options: list) -> tuple[str, str] | None:
    if option_id in {o[0] for o in options}:
        provider, model = option_id.split(":", 1)
        return provider, model
    return None


def stack_from(params) -> Stack:
    """Stack from UI choices ({"stt", "llm", "tts", "voice"} ids); anything missing/unknown -> .env default."""
    s = DEFAULT_STACK
    if p := _split(params.get("stt") or "", STT_OPTIONS):
        s = replace(s, stt_provider=p[0], stt_model=p[1])
    if p := _split(params.get("llm") or "", LLM_OPTIONS):
        s = replace(s, llm_provider=p[0], llm_model=p[1])
    if p := _split(params.get("tts") or "", TTS_OPTIONS):
        voice = params.get("voice")
        if voice not in VOICES[p[0]]:
            voice = DEFAULT_STACK.tts_voice if p[0] == DEFAULT_STACK.tts_provider else VOICES[p[0]][0]
        s = replace(s, tts_provider=p[0], tts_model=p[1], tts_voice=voice)
    return s


def stack_options() -> dict:
    """Everything the UI dropdowns need (options with key availability, voices, presets, default)."""
    opt = lambda options: [{"id": i, "label": label, "enabled": bool(api_key(i.split(":", 1)[0]))}
                           for i, label in options]
    return {"stt": opt(STT_OPTIONS), "llm": opt(LLM_OPTIONS), "tts": opt(TTS_OPTIONS), "voices": VOICES,
            "presets": [{"id": i, "label": label, "stt": a, "llm": b, "tts": c} for i, label, a, b, c in PRESETS],
            "default": DEFAULT_STACK.ids()}

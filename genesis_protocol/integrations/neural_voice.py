"""Speech synthesis for the GLUTEN voice console.

Gemini TTS is the primary voice when GEMINI_API_KEY is configured. It is the
same model family and prebuilt voice used by the singing path, so ordinary
conversation and singing no longer silently use unrelated voices. Edge Neural
TTS remains an optional no-key fallback; the browser voice remains the final
offline fallback.

The Gemini style instruction asks for natural conversational prosody rather
than singing: pitch variation, sentence intonation, subtle emphasis, and
human pauses. The model is not claimed to experience emotions.
"""
import asyncio
import base64
import io
import json
import os
import re
import threading
import urllib.error
import urllib.request
import wave
from collections import OrderedDict
from typing import Dict, Optional

MAX_CHARS = 600
MAX_AUDIO_BYTES = 8 * 1024 * 1024
CACHE_SIZE = 96
GEMINI_MODEL = "gemini-2.5-flash-preview-tts"
GEMINI_VOICE_ID = "gemini:Kore"
GEMINI_VOICE_NAME = "Kore"
GEMINI_SAMPLE_RATE = 24000
GEMINI_URL = (
    "https://generativelanguage.googleapis.com/v1beta/models/"
    f"{GEMINI_MODEL}:generateContent"
)

VOICES: Dict[str, Dict[str, str]] = {
    "en-IN-NeerjaNeural": {
        "label": "Neerja · natural (female)",
        "lang": "en-IN",
    },
    "hi-IN-SwaraNeural": {
        "label": "Swara · natural Hindi (female)",
        "lang": "hi-IN",
    },
    "en-IN-PrabhatNeural": {
        "label": "Prabhat · natural (male)",
        "lang": "en-IN",
    },
    "hi-IN-MadhurNeural": {
        "label": "Madhur · natural Hindi (male)",
        "lang": "hi-IN",
    },
}
DEFAULT_VOICE = "en-IN-NeerjaNeural"


class NeuralVoiceUnavailable(RuntimeError):
    """Raised when a clip cannot be produced. The caller uses device fallback."""


def _gemini_available() -> bool:
    return bool(os.environ.get("GEMINI_API_KEY", "").strip())


def _edge():
    try:
        import edge_tts  # noqa: F401
    except Exception as exc:  # noqa: BLE001 - absence is a normal state
        raise NeuralVoiceUnavailable(f"neural voices unavailable: {exc}") from exc
    return edge_tts


def _edge_available() -> bool:
    try:
        _edge()
    except NeuralVoiceUnavailable:
        return False
    return True


def available() -> bool:
    return _gemini_available() or _edge_available()


def preferred_voice() -> str:
    """Prefer the expressive Gemini voice, otherwise the free Edge voice."""
    if _gemini_available():
        return GEMINI_VOICE_ID
    return DEFAULT_VOICE if _edge_available() else ""


def supports_voice(voice: str) -> bool:
    if voice == GEMINI_VOICE_ID:
        return _gemini_available()
    return voice in VOICES and _edge_available()


def mime_type(voice: str) -> str:
    return "audio/wav" if voice == GEMINI_VOICE_ID else "audio/mpeg"


def status() -> dict:
    """Advertise only voice providers that are configured on this deployment."""
    gemini_ok = _gemini_available()
    edge_ok = _edge_available()
    voices = []
    if gemini_ok:
        voices.append({
            "id": GEMINI_VOICE_ID,
            "label": "GLUTEN · expressive Hindi/Hinglish (Gemini)",
            "lang": "hi-IN",
        })
    if edge_ok:
        voices.extend(
            {"id": name, "label": meta["label"], "lang": meta["lang"]}
            for name, meta in VOICES.items()
        )
    default = GEMINI_VOICE_ID if gemini_ok else (DEFAULT_VOICE if edge_ok else None)
    return {
        "available": bool(voices),
        "default": default,
        "provider": "gemini" if gemini_ok else ("edge" if edge_ok else None),
        "model": GEMINI_MODEL if gemini_ok else (None if not edge_ok else "Edge Neural TTS"),
        "voices": voices,
    }


def _rate_percent(rate: float) -> str:
    try:
        value = float(rate)
    except (TypeError, ValueError):
        value = 1.0
    value = max(0.7, min(1.3, value))
    return f"{int(round((value - 1.0) * 100)):+d}%"


def _clean(text: str) -> str:
    out = (text or "").strip()
    for junk in ("**", "__", "`", "#"):
        out = out.replace(junk, "")
    return out[:MAX_CHARS]


def _pcm_to_wav(pcm: bytes, rate: int = GEMINI_SAMPLE_RATE) -> bytes:
    if not pcm or len(pcm) % 2:
        raise NeuralVoiceUnavailable("Gemini TTS returned invalid PCM audio")
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(pcm)
    return output.getvalue()


def _gemini_synthesize(text: str, rate: float = 1.0) -> bytes:
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        raise NeuralVoiceUnavailable("Gemini TTS is not configured")
    pace = "slightly slower and unhurried" if rate < 0.95 else (
        "slightly brisker but still clear" if rate > 1.05 else "natural conversational pace"
    )
    instruction = (
        "Speak the following text exactly as written in natural Indian Hindi/Hinglish. "
        "Use a warm, calm, mature and confident conversational delivery. Convey the "
        "meaning through natural pitch variation, sentence intonation, subtle emphasis, "
        "and short human pauses. Use a " + pace + ". Keep pronunciation clear and "
        "consistent. Do not sing, do not add an introduction, and do not add or omit "
        "words. Text to speak:\n" + text
    )
    payload = {
        "contents": [{"parts": [{"text": instruction}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {
                "voiceConfig": {
                    "prebuiltVoiceConfig": {"voiceName": GEMINI_VOICE_NAME}
                },
                "languageCode": "hi-IN",
            },
        },
    }
    request = urllib.request.Request(
        GEMINI_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={"x-goog-api-key": key, "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=35) as response:
            body = json.loads(response.read() or b"{}")
        parts = body["candidates"][0]["content"]["parts"]
        audio_part = next(
            part.get("inlineData") or part.get("inline_data")
            for part in parts
            if part.get("inlineData") or part.get("inline_data")
        )
        encoded = audio_part["data"]
        if not isinstance(encoded, str):
            raise ValueError("audio data is not text")
        pcm = base64.b64decode(encoded, validate=True)
        if len(pcm) > MAX_AUDIO_BYTES:
            raise ValueError("audio response exceeds size limit")
        mime = str(audio_part.get("mimeType") or audio_part.get("mime_type") or "")
        match = re.search(r"rate=(\d+)", mime)
        sample_rate = int(match.group(1)) if match else GEMINI_SAMPLE_RATE
        return _pcm_to_wav(pcm, sample_rate)
    except Exception as exc:  # noqa: BLE001 - never expose provider payload or key
        raise NeuralVoiceUnavailable("Gemini speech synthesis failed") from exc


def synthesize(text: str, voice: Optional[str] = None, rate: float = 1.0) -> bytes:
    """Return WAV for Gemini or MP3 for Edge, or raise for device fallback."""
    spoken = _clean(text)
    if not spoken:
        raise NeuralVoiceUnavailable("nothing to say")
    if voice == GEMINI_VOICE_ID or voice in VOICES:
        chosen = voice
        if not supports_voice(chosen):
            raise NeuralVoiceUnavailable("selected speech provider is unavailable")
    else:
        chosen = preferred_voice()
    if not chosen:
        raise NeuralVoiceUnavailable("no server speech provider is configured")

    cached = _cache_get(chosen, rate, spoken)
    if cached is not None:
        return cached

    if chosen == GEMINI_VOICE_ID:
        audio = _gemini_synthesize(spoken, rate=rate)
    else:
        edge_tts = _edge()

        async def _run() -> bytes:
            data = bytearray()
            communicate = edge_tts.Communicate(
                spoken, chosen, rate=_rate_percent(rate)
            )
            async for chunk in communicate.stream():
                if chunk.get("type") == "audio" and chunk.get("data"):
                    data += chunk["data"]
            return bytes(data)

        try:
            audio = asyncio.run(_run())
        except Exception as exc:  # noqa: BLE001 - caller falls back to device
            raise NeuralVoiceUnavailable("Edge neural voice failed") from exc
        if not audio:
            raise NeuralVoiceUnavailable("Edge neural voice returned no audio")

    _cache_put(chosen, rate, spoken, audio)
    return audio


_CACHE: "OrderedDict[tuple, bytes]" = OrderedDict()
_CACHE_LOCK = threading.Lock()


def _cache_get(voice: str, rate: float, text: str) -> Optional[bytes]:
    key = (voice, round(float(rate or 1.0), 2), text)
    with _CACHE_LOCK:
        found = _CACHE.get(key)
        if found is not None:
            _CACHE.move_to_end(key)
        return found


def _cache_put(voice: str, rate: float, text: str, audio: bytes) -> None:
    key = (voice, round(float(rate or 1.0), 2), text)
    with _CACHE_LOCK:
        _CACHE[key] = audio
        while len(_CACHE) > CACHE_SIZE:
            _CACHE.popitem(last=False)

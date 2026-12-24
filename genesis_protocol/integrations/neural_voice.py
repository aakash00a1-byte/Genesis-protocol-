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
import time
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
# The preview TTS model answered a five-word sentence in 47.7s from the Space.
# A browser waits far less than that, and the free Edge voice answers in about a
# second, so Gemini gets a short leash and Edge takes over when it expires.
DEFAULT_GEMINI_TIMEOUT = 12.0
DEFAULT_PROVIDER_COOLDOWN = 300.0
_FAILED_UNTIL: Dict[str, float] = {}
_FAILURE_LOCK = threading.Lock()


def _gemini_timeout() -> float:
    try:
        value = float(os.environ.get("GLUTEN_GEMINI_TTS_TIMEOUT", "") or DEFAULT_GEMINI_TIMEOUT)
    except ValueError:
        return DEFAULT_GEMINI_TIMEOUT
    return value if value > 0 else DEFAULT_GEMINI_TIMEOUT


def _provider_cooldown() -> float:
    try:
        value = float(os.environ.get("GLUTEN_TTS_COOLDOWN", "") or DEFAULT_PROVIDER_COOLDOWN)
    except ValueError:
        return DEFAULT_PROVIDER_COOLDOWN
    return value if value >= 0 else DEFAULT_PROVIDER_COOLDOWN


def provider_failing(provider: str) -> bool:
    """True while a provider that just failed is being skipped.

    Without this, every request would spend the whole timeout on a provider that
    is known to be too slow before falling back, which is a bad trade for a UI.
    """
    with _FAILURE_LOCK:
        until = _FAILED_UNTIL.get(provider, 0.0)
        return until > time.monotonic()


def _mark_failing(provider: str) -> None:
    with _FAILURE_LOCK:
        _FAILED_UNTIL[provider] = time.monotonic() + _provider_cooldown()


def _mark_ok(provider: str) -> None:
    with _FAILURE_LOCK:
        _FAILED_UNTIL.pop(provider, None)


def reset_failure_memory() -> None:
    with _FAILURE_LOCK:
        _FAILED_UNTIL.clear()


def failing_providers() -> list:
    return [name for name in ("gemini", "edge") if provider_failing(name)]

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


def _prefer_gemini() -> bool:
    return os.environ.get("GLUTEN_PREFER_GEMINI_TTS", "").strip().lower() in {"1", "true", "yes"}


def preferred_voice() -> str:
    """The voice to use when the caller does not name one.

    Edge answers in about a second and Gemini took 47.7s for one sentence, so the
    fast engine is the default; ``GLUTEN_PREFER_GEMINI_TTS=1`` opts back in. A
    provider that just failed is never preferred: it is skipped until its
    cooldown expires, so a slow model cannot delay every reply.
    """
    if _prefer_gemini() and _gemini_available() and not provider_failing("gemini"):
        return GEMINI_VOICE_ID
    if _edge_available() and not provider_failing("edge"):
        return DEFAULT_VOICE
    if _gemini_available() and not provider_failing("gemini"):
        return GEMINI_VOICE_ID
    return GEMINI_VOICE_ID if _gemini_available() else (DEFAULT_VOICE if _edge_available() else "")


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
    # The default must be the voice that would actually be used, not the one
    # whose key exists: a failing provider is not a default.
    default = preferred_voice() or None
    # "provider" and "model" describe what will actually speak, not what is
    # configured: the two differed while a configured Gemini timed out on every
    # request, and the status page said everything was fine.
    if default == GEMINI_VOICE_ID:
        active_provider, active_model = "gemini", GEMINI_MODEL
    elif default:
        active_provider, active_model = "edge", "Edge Neural TTS"
    else:
        active_provider, active_model = None, None
    return {
        "available": bool(voices),
        "default": default,
        "provider": active_provider,
        "model": active_model,
        "failing": failing_providers(),
        "preferred": default,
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
        with urllib.request.urlopen(request, timeout=_gemini_timeout()) as response:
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


def _edge_synthesize(text: str, voice: str, rate: float = 1.0) -> bytes:
    edge_tts = _edge()

    async def _run() -> bytes:
        data = bytearray()
        communicate = edge_tts.Communicate(text, voice, rate=_rate_percent(rate))
        async for chunk in communicate.stream():
            if chunk.get("type") == "audio" and chunk.get("data"):
                data += chunk["data"]
        return bytes(data)

    audio = asyncio.run(_run())
    if not audio:
        raise NeuralVoiceUnavailable("Edge neural voice returned no audio")
    return audio


def synthesize_audio(text: str, voice: Optional[str] = None,
                     rate: float = 1.0) -> "tuple[bytes, str, str]":
    """(audio, mime_type, voice_used), falling back across providers.

    A provider that is configured is not the same as a provider that answers:
    the preview Gemini voice took 47.7s for one sentence and timed out, so every
    spoken reply silently became the device voice. Trying the other provider
    before giving up is what keeps the reply audible.
    """
    spoken = _clean(text)
    if not spoken:
        raise NeuralVoiceUnavailable("nothing to say")

    chosen = voice if (voice and supports_voice(voice)) else preferred_voice()
    if not chosen:
        raise NeuralVoiceUnavailable("no server speech provider is configured")

    cached = _cache_get(chosen, rate, spoken)
    if cached is not None:
        return cached, mime_type(chosen), chosen

    attempts = []
    if chosen == GEMINI_VOICE_ID:
        attempts.append(("gemini", GEMINI_VOICE_ID))
        if _edge_available():
            attempts.append(("edge", DEFAULT_VOICE))
    else:
        attempts.append(("edge", chosen))
        if _gemini_available():
            attempts.append(("gemini", GEMINI_VOICE_ID))

    failures = []
    for provider, voice_id in attempts:
        if provider_failing(provider):
            failures.append(f"{provider}: skipped after a recent failure")
            continue
        try:
            if provider == "gemini":
                audio = _gemini_synthesize(spoken, rate=rate)
            else:
                audio = _edge_synthesize(spoken, voice_id, rate=rate)
        except Exception as exc:  # noqa: BLE001 - the next provider may work
            _mark_failing(provider)
            failures.append(f"{provider}: {type(exc).__name__}")
            continue
        _mark_ok(provider)
        _cache_put(voice_id, rate, spoken, audio)
        return audio, mime_type(voice_id), voice_id

    raise NeuralVoiceUnavailable("; ".join(failures) or "no speech provider available")


def synthesize(text: str, voice: Optional[str] = None, rate: float = 1.0) -> bytes:
    """Return the audio only, for callers that do not need to know the provider."""
    return synthesize_audio(text, voice=voice, rate=rate)[0]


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

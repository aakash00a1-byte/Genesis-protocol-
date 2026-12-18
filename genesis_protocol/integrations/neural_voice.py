"""A human-sounding voice, for free.

The device's own text-to-speech is what the voice console used, and it is the
weakest part of it: on Android the Hinglish reply comes out in a flat
announcement voice. A paid neural service would fix that, and the project runs
on free tiers, so this uses the neural voices Microsoft ships for Edge's
read-aloud feature. No key, no account, no bill.

The voice choice is measured, not guessed. Each candidate was made to speak
Latin-script Hinglish, and the audio was transcribed back with Gemini:

    said : Haan boliye, main GLUTEN hoon.
    en-IN-NeerjaNeural  -> "हाँ, बोलिए, मैं ग्लूटन हूँ।"   (heard as real Hindi)
    hi-IN-SwaraNeural   -> "haan boliye mein gluten hoon"
    hi-IN-MadhurNeural  -> "Haan boliye, main Newton hoon"  (GLUTEN misread)
    en-IN-PrabhatNeural -> "Ha boliye main gluten hu"

An Indian-English voice reading Hinglish came back as Devanagari, which means it
sounded like Hindi rather than English-accented Hindi. That is why Neerja is the
default.

Nothing here overclaims. If the package is absent, `available()` is False and the
page keeps using the device voice; if a request fails, `synthesize` raises and
the page falls back for that sentence.
"""

import asyncio
import threading
from collections import OrderedDict
from typing import Dict, Optional

MAX_CHARS = 600
CACHE_SIZE = 96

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
    """Raised when a clip cannot be produced. The caller falls back."""


def _edge():
    try:
        import edge_tts  # noqa: F401
    except Exception as exc:  # noqa: BLE001 - absence is a normal state
        raise NeuralVoiceUnavailable(f"neural voices unavailable: {exc}") from exc
    return edge_tts


def available() -> bool:
    try:
        _edge()
    except NeuralVoiceUnavailable:
        return False
    return True


def status() -> dict:
    """What the UI may say about this path, without guessing."""
    ok = available()
    return {
        "available": ok,
        "default": DEFAULT_VOICE if ok else None,
        "voices": [
            {"id": name, "label": meta["label"], "lang": meta["lang"]}
            for name, meta in VOICES.items()
        ] if ok else [],
    }


def _rate_percent(rate: float) -> str:
    try:
        value = float(rate)
    except (TypeError, ValueError):
        value = 1.0
    value = max(0.7, min(1.3, value))
    return f"{int(round((value - 1.0) * 100)):+d}%"


def _clean(text: str) -> str:
    # The model is asked for speech, but a stray marker must never be read out.
    out = (text or "").strip()
    for junk in ("**", "__", "`", "#"):
        out = out.replace(junk, "")
    return out[:MAX_CHARS]


def synthesize(text: str, voice: Optional[str] = None, rate: float = 1.0) -> bytes:
    """Return MP3 bytes for ``text``, or raise ``NeuralVoiceUnavailable``."""
    spoken = _clean(text)
    if not spoken:
        raise NeuralVoiceUnavailable("nothing to say")
    chosen = voice if voice in VOICES else DEFAULT_VOICE

    cached = _cache_get(chosen, rate, spoken)
    if cached is not None:
        return cached

    edge_tts = _edge()

    async def _run() -> bytes:
        data = bytearray()
        communicate = edge_tts.Communicate(spoken, chosen, rate=_rate_percent(rate))
        async for chunk in communicate.stream():
            if chunk.get("type") == "audio" and chunk.get("data"):
                data += chunk["data"]
        return bytes(data)

    try:
        audio = asyncio.run(_run())
    except Exception as exc:  # noqa: BLE001 - any failure means "use the device voice"
        raise NeuralVoiceUnavailable(f"neural voice failed: {exc}") from exc
    if not audio:
        raise NeuralVoiceUnavailable("neural voice returned no audio")
    _cache_put(chosen, rate, spoken, audio)
    return audio


# A greeting is spoken dozens of times a session, and a neural clip costs a
# round trip. A tiny LRU keeps repeats instant without holding much memory.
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

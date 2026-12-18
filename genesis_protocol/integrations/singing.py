"""Singing, honestly.

Edge TTS cannot sing: it is a speech synthesiser, its pitch parameter is one
global shift per request, and each request carries its own padding, so stitching
shifted words together gives gaps and a wandering pitch, not a melody (measured,
not guessed). A music model is a different thing.

Gemini's TTS model accepts a style instruction, and asked to sing it produces a
real melody: sustained, quantised notes rather than a gliding speech contour
(again measured - see tests/test_singing.py for the check). It is a small,
simple melody, not a produced song, and the words can slur on the high notes.
So this module offers a song and says what it is, and never pretends to be
Suno or Udio.

Free-tier caveat: this uses the same GEMINI_API_KEY the rest of the app uses,
so it is subject to that key's quota. No key means no song, and the caller is
told so instead of being handed silence.
"""

from __future__ import annotations

import base64
import io
import json
import os
import urllib.error
import urllib.request
import wave
from typing import Optional

TTS_MODEL = "gemini-2.5-flash-preview-tts"
TTS_URL = (
    "https://generativelanguage.googleapis.com/v1beta/models/"
    f"{TTS_MODEL}:generateContent"
)
DEFAULT_VOICE = "Kore"
SAMPLE_RATE = 24000

SING_PROMPT = (
    "Sing these lines as one short song, in a simple cheerful melody, "
    "with a steady rhythm and clear words. Sing in Hindi/Hinglish as written. "
    "Do not speak the lines, do not add an introduction, do not add words: "
    "{lyrics}"
)

UNAVAILABLE = (
    "Gaana abhi nahi ban paya - music wale model ka quota ya key nahi mila. "
    "Baat normal awaaz me kar sakta hoon."
)


class SingingUnavailable(RuntimeError):
    """The song could not be produced; the message is safe to show a user."""


def is_configured() -> bool:
    return bool(os.environ.get("GEMINI_API_KEY"))


def pcm_to_wav(pcm: bytes, rate: int = SAMPLE_RATE) -> bytes:
    """Wrap raw 16-bit mono PCM in a WAV header a browser can play."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(pcm)
    return buf.getvalue()


def sing(lyrics: str, voice: Optional[str] = None, timeout: int = 120) -> bytes:
    """Sing ``lyrics`` and return WAV bytes.

    Raises ``SingingUnavailable`` with a sentence a caller may show; the
    provider's own error text is never passed through, because it can carry a
    key or an internal path.
    """
    text = (lyrics or "").strip()
    if not text:
        raise SingingUnavailable("Gaana likhne ke liye kuch shabd chahiye.")
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        raise SingingUnavailable(UNAVAILABLE)

    payload = {
        "contents": [{"parts": [{"text": SING_PROMPT.format(lyrics=text)}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {
                "voiceConfig": {
                    "prebuiltVoiceConfig": {"voiceName": voice or DEFAULT_VOICE}
                }
            },
        },
    }
    request = urllib.request.Request(
        TTS_URL,
        data=json.dumps(payload).encode(),
        headers={"x-goog-api-key": key, "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = json.load(response)
    except urllib.error.HTTPError as exc:
        raise SingingUnavailable(UNAVAILABLE) from exc
    except Exception as exc:  # noqa: BLE001 - network shape varies by host
        raise SingingUnavailable(UNAVAILABLE) from exc

    try:
        part = body["candidates"][0]["content"]["parts"][0]["inlineData"]
        pcm = base64.b64decode(part["data"])
    except (KeyError, IndexError, TypeError) as exc:
        raise SingingUnavailable(UNAVAILABLE) from exc
    if not pcm:
        raise SingingUnavailable(UNAVAILABLE)
    return pcm_to_wav(pcm)

"""Speech-to-text for the voice console.

The browser does its own recognition wherever it can (the Web Speech API), so
this module only exists for the browsers that have none: Safari and Firefox
record a clip and post it here.

Two providers, tried in order, because the two keys are not equally reliable:

* ``gemini`` - ``generateContent`` with the audio inline. Verified live
  (``gemini-2.5-flash`` answered a WAV in 2026-11-24) and it handles Hindi.
* ``groq`` - Whisper ``whisper-large-v3-turbo``. Faster and cheaper per second
  of audio when the key is valid.

Text-to-speech stays in the browser on purpose. Groq's TTS models are
English-only, and this product answers in Hinglish, so a server voice would read
Hindi words with an English mouth. ``speechSynthesis`` ships real ``hi-IN``
voices, costs nothing and needs no round trip.

Nothing here invents capability: with no usable key the status says so and
``transcribe`` raises, which the route turns into a 503 carrying the fix.
"""

import base64
import json
import os
from typing import Any, Dict, List, Optional

import httpx

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
GEMINI_MODEL = "gemini-2.5-flash"

GROQ_TRANSCRIBE_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
GROQ_MODEL = "whisper-large-v3-turbo"

PROVIDERS = ("gemini", "groq")

GEMINI_PROMPT = (
    "Transcribe the speech in this audio exactly as spoken, keeping the speaker's "
    "own language and script (Hindi in Devanagari, English in Latin). Set "
    "has_speech to false and leave text empty when the clip holds no human speech "
    "- silence, a tone, music or noise. Never guess words that were not said: an "
    "invented transcript is worse than an empty one."
)

# Asking for JSON is not decoration. A bare "reply with the transcript" made the
# model answer a pure 440 Hz tone with a Hindi place name, which would have been
# sent to chat as if the user had said it. The flag is what makes "no speech"
# representable, so the client can say nothing instead of answering nonsense.
GEMINI_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "has_speech": {"type": "BOOLEAN"},
        "text": {"type": "STRING"},
    },
    "required": ["has_speech", "text"],
}

# A minute of dictation is well under 1 MB at MediaRecorder bitrates. 8 MB leaves
# room for a long clip without letting a caller fill the disk.
MAX_AUDIO_BYTES = 8 * 1024 * 1024

ALLOWED_TYPES = {
    "audio/webm",
    "audio/ogg",
    "audio/mp4",
    "audio/mpeg",
    "audio/wav",
    "audio/x-wav",
    "audio/flac",
    "audio/m4a",
}

DEFAULT_TYPE = "audio/webm"


DEFAULT_UNAVAILABLE = "Server-side transcription is unavailable right now."


class VoiceUnavailable(RuntimeError):
    """Raised when no configured provider could transcribe the clip.

    ``str(exc)`` is the detail for the log: it may carry a provider's response
    body, so it never reaches a caller. ``exc.public`` is the vetted sentence
    the route returns instead.
    """

    def __init__(self, detail: str, public: Optional[str] = None):
        super().__init__(detail)
        self.public = public or DEFAULT_UNAVAILABLE


def _gemini_key() -> str:
    return os.getenv("GEMINI_API_KEY", "").strip()


def _groq_key() -> str:
    return os.getenv("GROQ_API_KEY", "").strip()


def _configured() -> List[Dict[str, Any]]:
    out = []
    if _gemini_key():
        out.append({"name": "gemini", "model": GEMINI_MODEL})
    if _groq_key():
        out.append({"name": "groq", "model": GROQ_MODEL})
    return out


def type_allowed(content_type: str) -> bool:
    return (content_type or "").split(";")[0].strip().lower() in ALLOWED_TYPES


def status() -> Dict[str, Any]:
    """What this deployment can actually do, in booleans and words.

    The page decides between browser recognition and this endpoint from it, so
    an unconfigured deployment is visible instead of discovered on the first
    failed attempt.
    """
    configured = _configured()
    return {
        "server_stt": bool(configured),
        "server_stt_provider": configured[0]["name"] if configured else None,
        "server_stt_model": configured[0]["model"] if configured else None,
        "providers": [
            {"name": "gemini", "model": GEMINI_MODEL, "configured": bool(_gemini_key())},
            {"name": "groq", "model": GROQ_MODEL, "configured": bool(_groq_key())},
        ],
        "max_audio_bytes": MAX_AUDIO_BYTES,
        "tts": "browser",
        "tts_reason": (
            "speechSynthesis runs on the device: it has real hi-IN voices, "
            "costs nothing and works offline. Server TTS would be English-only."
        ),
        "reason": None if configured else (
            "Neither GEMINI_API_KEY nor GROQ_API_KEY is set, so server-side "
            "transcription is off. Chrome, Edge and Android use the browser's "
            "own recognition and do not need it."
        ),
    }


def _gemini_transcribe(
    data: bytes, content_type: str, language: Optional[str], client: httpx.Client
) -> Dict[str, Any]:
    key = _gemini_key()
    prompt = GEMINI_PROMPT
    if language:
        prompt += f" The speaker is speaking {language}."
    body = {
        "contents": [
            {
                "parts": [
                    {"text": prompt},
                    {
                        "inline_data": {
                            "mime_type": content_type,
                            "data": base64.b64encode(data).decode("ascii"),
                        }
                    },
                ]
            }
        ],
        "generationConfig": {
            "temperature": 0,
            "responseMimeType": "application/json",
            "responseSchema": GEMINI_SCHEMA,
        },
    }
    response = client.post(
        GEMINI_URL.format(model=GEMINI_MODEL),
        headers={"x-goog-api-key": key, "Content-Type": "application/json"},
        json=body,
        timeout=90,
    )
    if response.status_code in (401, 403):
        raise VoiceUnavailable(
            f"Gemini rejected the API key ({response.status_code}). Rotate GEMINI_API_KEY.",
            public="The transcription provider rejected the API key (Gemini).",
        )
    if response.status_code == 429:
        raise VoiceUnavailable(
            "Gemini rate-limited the transcription (429). Try again shortly.",
            public="The transcription provider is rate-limiting right now. Try again shortly.",
        )
    if response.status_code >= 400:
        detail = response.text[:200].replace("\n", " ")
        raise VoiceUnavailable(
            f"Gemini transcription failed ({response.status_code}): {detail}",
            public=f"The transcription provider returned an error ({response.status_code}).",
        )

    payload = response.json()
    candidates = payload.get("candidates") or []
    if not candidates:
        raise VoiceUnavailable(
            "Gemini returned no candidate for the audio.",
            public="The transcription provider returned nothing for that clip.",
        )
    parts = (candidates[0].get("content") or {}).get("parts") or []
    raw = "".join(p.get("text", "") for p in parts).strip()

    has_speech = True
    text = raw.strip('"')
    try:
        parsed = json.loads(raw)
    except ValueError:
        parsed = None
    if isinstance(parsed, dict):
        has_speech = bool(parsed.get("has_speech", True))
        text = str(parsed.get("text") or "").strip()

    if not has_speech:
        text = ""
    return {
        "text": text,
        "has_speech": has_speech,
        "language": language,
        "model": GEMINI_MODEL,
        "provider": "gemini",
    }


def _groq_transcribe(
    data: bytes,
    filename: str,
    content_type: str,
    language: Optional[str],
    client: httpx.Client,
) -> Dict[str, Any]:
    key = _groq_key()
    payload = {"model": GROQ_MODEL, "response_format": "json"}
    if language:
        payload["language"] = language
    response = client.post(
        GROQ_TRANSCRIBE_URL,
        headers={"Authorization": f"Bearer {key}"},
        files={"file": (filename, data, content_type)},
        data=payload,
        timeout=90,
    )
    if response.status_code == 401:
        raise VoiceUnavailable(
            "Groq rejected the API key (401). Rotate GROQ_API_KEY.",
            public="The transcription provider rejected the API key (Groq).",
        )
    if response.status_code == 429:
        raise VoiceUnavailable(
            "Groq rate-limited the transcription (429). Try again shortly.",
            public="The transcription provider is rate-limiting right now. Try again shortly.",
        )
    if response.status_code >= 400:
        detail = response.text[:200].replace("\n", " ")
        raise VoiceUnavailable(
            f"Groq transcription failed ({response.status_code}): {detail}",
            public=f"The transcription provider returned an error ({response.status_code}).",
        )

    body = response.json()
    text = (body.get("text") or "").strip()
    return {
        "text": text,
        "has_speech": bool(text),
        "language": body.get("language") or language,
        "model": GROQ_MODEL,
        "provider": "groq",
    }


def transcribe(
    data: bytes,
    filename: str = "clip.webm",
    content_type: str = DEFAULT_TYPE,
    language: Optional[str] = None,
    provider: Optional[str] = None,
    client: Optional[httpx.Client] = None,
) -> Dict[str, Any]:
    """Transcribe one clip, trying each configured provider in turn.

    ``provider`` forces one (tests use it); otherwise the first configured
    provider wins and a failure falls through to the next. ``client`` exists so
    tests can drive the parsing without a network call.
    """
    if not data:
        raise ValueError("empty audio")
    if len(data) > MAX_AUDIO_BYTES:
        raise ValueError(f"audio exceeds {MAX_AUDIO_BYTES} bytes")
    content_type = (content_type or DEFAULT_TYPE).split(";")[0].strip().lower()
    if not type_allowed(content_type):
        raise ValueError(f"unsupported audio type: {content_type}")

    candidates = [p["name"] for p in _configured()]
    if provider:
        candidates = [provider]
    if not candidates:
        raise VoiceUnavailable(
            "Server-side transcription is not configured (GEMINI_API_KEY / "
            "GROQ_API_KEY). Use a browser with the Web Speech API, or set a key.",
            public=(
                "Server-side transcription is not configured: set GEMINI_API_KEY "
                "or GROQ_API_KEY. Chrome, Edge and Android use the browser's own "
                "recognition and do not need it."
            ),
        )

    owns_client = client is None
    http = client or httpx.Client(timeout=90)
    failures = []
    publics = []
    try:
        for name in candidates:
            try:
                if name == "gemini":
                    return _gemini_transcribe(data, content_type, language, http)
                if name == "groq":
                    return _groq_transcribe(data, filename, content_type, language, http)
                raise VoiceUnavailable(
                    f"unknown transcription provider: {name}",
                    public="No transcription provider is available here.",
                )
            except VoiceUnavailable as exc:
                failures.append(f"{name}: {exc}")
                publics.append(exc.public)
    finally:
        if owns_client:
            http.close()

    raise VoiceUnavailable("; ".join(failures), public="; ".join(publics))

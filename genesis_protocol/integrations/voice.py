"""Speech in, speech out, for the voice console.

Two halves:

* **Transcription** (the browsers with no recognition: Safari and Firefox
  record a clip and post it here).
* **The spoken reply** (``stream_reply``). A voice turn is spoken, not read, so
  it is generated for speech - short, Hinglish, no markdown - and streamed a
  sentence at a time so the first words are audible while the rest is still
  being written.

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
import re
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


def _tts_report() -> Dict[str, Any]:
    """Which voice actually speaks a reply, read from the TTS module itself.

    This used to say "browser, because server TTS would be English-only" - true
    before Gemini TTS existed, and a false limit afterwards. Ask the module that
    synthesises instead of describing it from memory.
    """
    try:
        from genesis_protocol.integrations import neural_voice

        report = neural_voice.status()
    except Exception:  # noqa: BLE001 - a missing TTS module is a browser-only deployment
        return {
            "tts": "browser",
            "tts_reason": "no server voice is available, so the device speaks the reply.",
        }
    if report.get("available"):
        return {
            "tts": report.get("provider") or "server",
            "tts_reason": (
                f"replies are spoken by {report.get('model')} on the server; "
                "the device voice is the fallback when it fails."
            ),
        }
    return {
        "tts": "browser",
        "tts_reason": (
            "no server voice is configured, so the device's own speechSynthesis "
            "speaks the reply."
        ),
    }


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
        "chat_stream": bool(_gemini_key()),
        "chat_model": GEMINI_MODEL if _gemini_key() else None,
        "chat_reason": None if _gemini_key() else (
            "GEMINI_API_KEY is not set, so a spoken reply falls back to the "
            "provider chain and arrives in one piece instead of streaming."
        ),
        **_tts_report(),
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


# --------------------------------------------------------------- spoken reply

GEMINI_STREAM_URL = (
    "https://generativelanguage.googleapis.com/v1beta/models/{model}:streamGenerateContent?alt=sse"
)

# A voice turn is heard once and cannot be re-read, so it is written for the
# ear: short, plain, no markup. The same prompt is why the reply is quick - a
# two-sentence answer finishes generating in a fraction of the time a paragraph
# does, and generation time is what the speaker waits through.
# The user is talking to a voice assistant, not typing at a chatbot. The old
# prompt asked for "one or two short sentences" and still got chat-shaped
# replies: "hello! how are you, how can I help you, you can talk to me about
# AI..." - a self-introduction and an offer of help instead of an answer. A
# spoken assistant answers, and when it has nothing to answer it asks one short
# question. Naming the banned shapes is what keeps them out.
VOICE_SYSTEM_PROMPT = (
    "You are GLUTEN, a voice assistant. The user is speaking to you out loud, so "
    "every reply is heard, not read. Speak like a person: one short sentence, "
    "about twenty-five words, unless the user asks for detail. Answer in "
    "Hinglish, in the user's own language. "
    "Never do these, in any language: introduce yourself; say your name unless "
    "asked; describe what you can do; offer help. These exact shapes are "
    "banned: 'how can I help you', 'kaise madad karun', 'main aapki kya "
    "sahayata kar sakta hoon', 'bataiye main aapke liye kya kar sakta hoon', "
    "'aap kuch bhi pooch sakte hain', 'let me know', 'main ready hoon'. Never "
    "end a reply with an offer of help or a question about what to do next. "
    "Also never mention AI, models, prompts, 'AI Sangh' or how you were built. "
    "If the user only greets you, greet back in a few words and ask what they "
    "need - nothing else. If the request is unclear, ask one short question "
    "instead of guessing. No markdown, bullets, headings, emoji or code. If a "
    "fact has to be live and you do not have it, say in one line that you cannot "
    "confirm it rather than guessing. "
    "Never refuse flatly. If something cannot be done, say in one line what you "
    "cannot do and then what you can do instead. You can sing: the voice page "
    "writes two lines and sings them when asked 'gaana sunao <topic>'. Asked to "
    "sing, say in one line that you can and how to ask - it is a short simple "
    "melody, not a produced track, so do not oversell it and never deny that "
    "you can sing."
)

# The owner is not 'the user'. He built this thing, he is the only one who may
# approve a merge, and he should be spoken to as himself. Without this the
# assistant answered its own creator as a stranger.
OWNER_CONTEXT = (
    " You are speaking with {name} - your owner and creator. He built you and he "
    "is the only person who can approve your changes. Speak to him directly as "
    "{name}, not as 'the user'. You know him; do not ask who he is. You may call "
    "him boss. If he asks you to do something you cannot do, tell him plainly "
    "what you can do instead - never a flat refusal."
)


def system_prompt(owner_name: Optional[str] = None) -> str:
    """The spoken-turn prompt, with the listener named when it is the owner."""
    if owner_name:
        return VOICE_SYSTEM_PROMPT + OWNER_CONTEXT.format(name=owner_name)
    return VOICE_SYSTEM_PROMPT


# A greeting is not a request, so a model has nothing to answer. Asked anyway,
# every model produced the same chat shape: "Hello! How can I help you, you can
# talk to me about anything" - an introduction and an offer of help, spoken into
# someone's ear. An assistant just says "boliye". Answering it here costs no
# round trip and cannot drift.
_GREETING_ONLY = frozenset({
    "hi", "hii", "hiii", "hlo", "helo", "hello", "hey", "yo", "namaste",
    "namaskar", "namaskaar", "salam", "assalam", "hola", "sup", "wassup",
    "whats up", "gm", "gn", "good morning", "good evening", "good afternoon",
    "good night", "hello hello", "hlo hlo", "hi hi", "hey hey",
    "hello gluten", "hi gluten", "hey gluten", "hlo gluten", "namaste gluten",
})
_HOW_ARE_YOU = frozenset({
    "kya haal", "kya haal hai", "kaise ho", "kaise hain", "kaisa hai",
    "how are you", "how r u", "kya chal raha hai",
})

GREETING_REPLY = "Haan, boliye."
HOW_ARE_YOU_REPLY = "Main badhiya hoon, aap boliye."


def _spoken_form(text: str) -> str:
    cleaned = re.sub(r"[^\w\s]", " ", (text or "").lower())
    return " ".join(cleaned.split())


def spoken_greeting(message: str) -> Optional[str]:
    """The spoken reply for a message that is only a greeting, else ``None``."""
    said = _spoken_form(message)
    if not said:
        return None
    if said in _GREETING_ONLY:
        return GREETING_REPLY
    if said in _HOW_ARE_YOU:
        return HOW_ARE_YOU_REPLY
    return None


def _gemini_contents(message: str, history: Optional[List[Dict[str, str]]]) -> List[Dict[str, Any]]:
    contents: List[Dict[str, Any]] = []
    for turn in history or []:
        role = "model" if turn.get("role") == "assistant" else "user"
        text = (turn.get("content") or "").strip()
        if text:
            contents.append({"role": role, "parts": [{"text": text}]})
    contents.append({"role": "user", "parts": [{"text": message}]})
    return contents


def _gemini_delta(payload: Dict[str, Any]) -> str:
    for candidate in payload.get("candidates") or []:
        for part in (candidate.get("content") or {}).get("parts") or []:
            text = part.get("text")
            if text:
                return text
    return ""


def stream_reply(
    message: str,
    history: Optional[List[Dict[str, str]]] = None,
    api_key: Optional[str] = None,
    model: Optional[str] = None,
    max_tokens: int = 160,
    client: Optional[httpx.Client] = None,
    owner_name: Optional[str] = None,
):
    """Yield ``(kind, value)`` for one spoken turn.

    ``delta`` carries text as it is generated, ``meta`` carries the provider and
    model that answered, ``error`` carries a vetted sentence. Streaming first
    matters more than the provider: the first sentence reaches the speaker while
    the model is still writing the second.
    """
    greeting = spoken_greeting(message)
    if greeting:
        yield ("delta", greeting)
        yield ("meta", {"provider": "local", "model": "greeting"})
        return

    key = api_key or os.getenv("GEMINI_API_KEY")
    chosen = model or GEMINI_MODEL
    prompt = system_prompt(owner_name)
    failures: List[str] = []

    if key:
        owns_client = client is None
        http = client or httpx.Client(timeout=90)
        payload = {
            "systemInstruction": {"parts": [{"text": prompt}]},
            "contents": _gemini_contents(message, history),
            "generationConfig": {"maxOutputTokens": max_tokens, "temperature": 0.7},
        }
        spoken = False
        try:
            with http.stream(
                "POST",
                GEMINI_STREAM_URL.format(model=chosen),
                headers={"x-goog-api-key": key, "Content-Type": "application/json"},
                json=payload,
            ) as response:
                if response.status_code >= 400:
                    response.read()
                    failures.append(f"gemini stream {response.status_code}")
                else:
                    for line in response.iter_lines():
                        if not line.startswith("data:"):
                            continue
                        body = line[5:].strip()
                        if not body or body == "[DONE]":
                            continue
                        try:
                            delta = _gemini_delta(json.loads(body))
                        except ValueError:
                            continue
                        if delta:
                            spoken = True
                            yield "delta", delta
        except httpx.HTTPError as exc:
            failures.append(f"gemini stream {type(exc).__name__}: {exc}")
        finally:
            if owns_client:
                http.close()

        if spoken:
            yield "meta", {"provider": "gemini", "model": chosen}
            return

    # Streaming is an optimisation, never a requirement: with no Gemini key, or
    # with Gemini failing before a single word, answer through the normal chain
    # and hand the whole reply over as one delta.
    try:
        text, provider, used_model = _chain_reply(message, history, owner_name)
    except VoiceUnavailable as exc:
        failures.append(str(exc))
        yield "error", exc.public
        return

    if not text:
        yield "error", DEFAULT_UNAVAILABLE
        return
    yield "delta", text
    yield "meta", {"provider": provider, "model": used_model}


def _chain_reply(message: str, history: Optional[List[Dict[str, str]]], owner_name: Optional[str] = None):
    """Non-streaming fallback: the canonical provider chain, run to completion."""
    import asyncio

    from genesis_protocol.ai.provider_chain import get_provider_chain

    messages = [{"role": "system", "content": system_prompt(owner_name)}]
    messages.extend(history or [])
    messages.append({"role": "user", "content": message})

    loop = asyncio.new_event_loop()
    try:
        result = loop.run_until_complete(
            get_provider_chain().call(messages, max_tokens=160)
        )
    except Exception as exc:  # noqa: BLE001 - reported, never echoed to a caller
        raise VoiceUnavailable(f"provider chain failed: {exc}") from exc
    finally:
        loop.close()

    if not result.success or not result.response:
        raise VoiceUnavailable(f"provider chain failed: {result.error}")
    # AIResponse carries `content`; a provider may expose `text`. Reading only
    # one of them silently turned every fallback reply into an empty answer.
    text = ""
    for field in ("content", "text"):
        value = getattr(result.response, field, None)
        if isinstance(value, str) and value.strip():
            text = value.strip()
            break
    return text, result.provider_used, result.model_used


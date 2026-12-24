"""The voice console: server transcription, its routes, and the page contract.

The browser does its own recognition where it can, so these tests cover the
half that runs on the server: the Groq Whisper call, what ``status()`` admits
about availability, and the two routes that Safari and Firefox use.

They also pin the page's honesty rules: it must handle a 401, it must not name a
model it does not know, and it must keep the barge-in and hands-free wiring.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from genesis_protocol.integrations import voice as voicemod

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = ROOT / "web" / "templates" / "voice.html"
SCRIPT = ROOT / "web" / "static" / "js" / "voice-live.js"


class _FakeResponse:
    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload
        self.text = text

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


class _FakeClient:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def post(self, url, headers=None, files=None, data=None, json=None, timeout=None):
        self.calls.append(
            {"url": url, "headers": headers, "files": files, "data": data, "json": json}
        )
        return self.response

    def close(self):
        pass


def _gemini_ok(text="namaste"):
    return _FakeResponse(200, {"candidates": [{"content": {"parts": [{"text": text}]}}]})


@pytest.fixture
def no_key(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)


@pytest.fixture
def with_key(monkeypatch):
    """Groq only: the tests below drive the Groq branch explicitly."""
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("GROQ_API_KEY", "test-key-not-real")


@pytest.fixture
def gemini_key(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-not-real")


# --------------------------------------------------------------------- status
def test_status_is_honest_without_a_key(no_key):
    status = voicemod.status()
    assert status["server_stt"] is False
    assert status["server_stt_model"] is None
    assert "GEMINI_API_KEY" in (status["reason"] or "")
    # The voice that speaks is read from the TTS module, so with no key it is the
    # free Edge voice or the device - never a server voice that is not there.
    assert status["tts"] in {"browser", "edge"}
    assert "English-only" not in status["tts_reason"]
    assert [p["configured"] for p in status["providers"]] == [False, False]


def test_the_status_names_the_voice_that_actually_speaks(gemini_key, monkeypatch):
    """It said "browser, because server TTS would be English-only" after a server
    voice was already available - a false limit. It must name the engine that
    will really speak, which is the fast one unless Gemini is opted in."""
    monkeypatch.delenv("GLUTEN_PREFER_GEMINI_TTS", raising=False)
    status = voicemod.status()
    assert status["tts"] == "edge", "a server voice speaks; it is just not Gemini"
    assert "English-only" not in status["tts_reason"]
    assert "edge" in status["tts_reason"].lower()

    monkeypatch.setenv("GLUTEN_PREFER_GEMINI_TTS", "1")
    status = voicemod.status()
    assert status["tts"] == "gemini"
    assert "gemini" in status["tts_reason"].lower()


def test_status_reports_the_model_when_configured(with_key):
    status = voicemod.status()
    assert status["server_stt"] is True
    assert status["server_stt_model"] == voicemod.GROQ_MODEL
    assert status["reason"] is None


def test_the_status_payload_has_one_countable_list(gemini_key):
    """The hero chip counts the first array in the payload.

    Flask sorts JSON keys, so any extra array in this object (a sorted list of
    allowed types, say) wins the count and the chip reads a nonsense number.
    `providers` must stay the only list here.
    """
    import json

    payload = json.loads(json.dumps(voicemod.status(), sort_keys=True))
    lists = [k for k, v in payload.items() if isinstance(v, list)]
    assert lists == ["providers"], f"unexpected arrays in the status payload: {lists}"


def test_status_never_leaks_the_key(with_key):
    blob = repr(voicemod.status())
    assert "test-key-not-real" not in blob


# ----------------------------------------------------------------- transcribe
def test_gemini_is_preferred_when_both_keys_are_set(gemini_key, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key-not-real")
    status = voicemod.status()
    assert status["server_stt_provider"] == "gemini"
    assert [p["name"] for p in status["providers"]] == ["gemini", "groq"]


def test_transcribe_without_a_key_raises(no_key):
    with pytest.raises(voicemod.VoiceUnavailable) as exc:
        voicemod.transcribe(b"audio", client=_FakeClient(_FakeResponse()))
    assert "GEMINI_API_KEY" in str(exc.value)


def test_gemini_branch_sends_the_audio_inline(gemini_key):
    client = _FakeClient(_gemini_ok("  namaste duniya  "))
    result = voicemod.transcribe(b"audio", content_type="audio/wav", client=client)
    assert result["text"] == "namaste duniya"
    assert result["provider"] == "gemini"
    assert result["model"] == voicemod.GEMINI_MODEL
    call = client.calls[0]
    assert call["headers"]["x-goog-api-key"] == "test-gemini-not-real"
    parts = call["json"]["contents"][0]["parts"]
    assert parts[0]["text"].startswith("Transcribe")
    assert parts[1]["inline_data"]["mime_type"] == "audio/wav"
    assert parts[1]["inline_data"]["data"] == "YXVkaW8="  # base64("audio")


def test_gemini_json_reply_is_unpacked(gemini_key):
    client = _FakeClient(_gemini_ok('{"has_speech": true, "text": "haan bolo"}'))
    result = voicemod.transcribe(b"audio", content_type="audio/wav", client=client)
    assert result["text"] == "haan bolo"
    assert result["has_speech"] is True


def test_gemini_no_speech_yields_an_empty_transcript(gemini_key):
    """A tone must not become a sentence the user never said.

    Verified live: with a plain "reply with the transcript" prompt, a 440 Hz
    tone came back as a Hindi place name and would have been sent to chat.
    """
    client = _FakeClient(_gemini_ok('{"has_speech": false, "text": "chandigarh"}'))
    result = voicemod.transcribe(b"audio", content_type="audio/wav", client=client)
    assert result["has_speech"] is False
    assert result["text"] == ""


def test_gemini_plain_text_still_works(gemini_key):
    """The schema is a request, not a guarantee: parse both shapes."""
    client = _FakeClient(_gemini_ok('"namaste"'))
    result = voicemod.transcribe(b"audio", content_type="audio/wav", client=client)
    assert result["text"] == "namaste"


def test_gemini_request_asks_for_structured_output(gemini_key):
    client = _FakeClient(_gemini_ok('{"has_speech": true, "text": "hi"}'))
    voicemod.transcribe(b"audio", content_type="audio/wav", client=client)
    config = client.calls[0]["json"]["generationConfig"]
    assert config["responseMimeType"] == "application/json"
    assert "has_speech" in config["responseSchema"]["properties"]


def test_a_failing_provider_falls_through_to_the_next(gemini_key, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key-not-real")

    class _Sequence(_FakeClient):
        def __init__(self, responses):
            super().__init__(None)
            self.queue = list(responses)

        def post(self, url, **kwargs):
            self.calls.append({"url": url, "kwargs": kwargs})
            return self.queue.pop(0)

    seq = _Sequence([
        _FakeResponse(500, {"error": "boom"}, text="boom"),        # gemini fails
        _FakeResponse(200, {"text": "from groq", "language": "hi"}),  # groq answers
    ])
    result = voicemod.transcribe(b"audio", client=seq)
    assert result["provider"] == "groq"
    assert result["text"] == "from groq"
    assert len(seq.calls) == 2


def test_every_provider_failing_reports_all_of_them(gemini_key, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key-not-real")

    class _AllFail(_FakeClient):
        def post(self, url, **kwargs):
            self.calls.append(url)
            return _FakeResponse(500, {"error": "boom"}, text="boom")

    with pytest.raises(voicemod.VoiceUnavailable) as exc:
        voicemod.transcribe(b"audio", client=_AllFail(None))
    message = str(exc.value)
    assert "gemini" in message and "groq" in message


def test_transcribe_parses_the_reply(with_key):
    client = _FakeClient(_FakeResponse(200, {"text": "  namaste  ", "language": "hi"}))
    result = voicemod.transcribe(b"audio", client=client)
    assert result["text"] == "namaste"
    assert result["language"] == "hi"
    assert result["model"] == voicemod.GROQ_MODEL
    call = client.calls[0]
    assert call["url"] == voicemod.GROQ_TRANSCRIBE_URL
    assert call["headers"]["Authorization"] == "Bearer test-key-not-real"
    assert call["data"]["model"] == voicemod.GROQ_MODEL
    assert call["files"]["file"][1] == b"audio"


def test_transcribe_passes_the_language_through(with_key):
    client = _FakeClient(_FakeResponse(200, {"text": "ok"}))
    voicemod.transcribe(b"audio", language="hi", client=client)
    assert client.calls[0]["data"]["language"] == "hi"


@pytest.mark.parametrize("code,needle", [(401, "rotate"), (429, "rate"), (500, "failed")])
def test_transcribe_maps_failures_to_a_stated_reason(with_key, code, needle):
    client = _FakeClient(_FakeResponse(code, {"error": "nope"}, text="nope"))
    with pytest.raises(voicemod.VoiceUnavailable) as exc:
        voicemod.transcribe(b"audio", client=client)
    assert needle in str(exc.value).lower()


def test_transcribe_rejects_empty_and_oversized_audio(with_key):
    with pytest.raises(ValueError):
        voicemod.transcribe(b"", client=_FakeClient(_FakeResponse()))
    with pytest.raises(ValueError):
        voicemod.transcribe(
            b"x" * (voicemod.MAX_AUDIO_BYTES + 1), client=_FakeClient(_FakeResponse())
        )


def test_type_allowlist():
    assert voicemod.type_allowed("audio/webm;codecs=opus")
    assert voicemod.type_allowed("audio/mp4")
    assert not voicemod.type_allowed("text/plain")
    assert not voicemod.type_allowed("")


# --------------------------------------------------------------------- routes
@pytest.fixture
def client():
    import web.app as appmod

    appmod.app.config["TESTING"] = True
    return appmod.app.test_client()


def _login(client):
    with client.session_transaction() as sess:
        sess["user_id"] = 1
        sess["username"] = "someone"
        sess["role"] = "admin"


def test_voice_routes_exist():
    from web.app import app

    rules = {str(r) for r in app.url_map.iter_rules()}
    assert "/api/voice/status" in rules
    assert "/api/voice/transcribe" in rules


@pytest.mark.parametrize("method,path", [
    ("get", "/api/voice/status"),
    ("post", "/api/voice/transcribe"),
])
def test_voice_routes_require_login(client, method, path):
    response = getattr(client, method)(path)
    assert response.status_code == 401
    assert response.is_json


def test_status_route_answers_json_when_logged_in(client, no_key):
    _login(client)
    response = client.get("/api/voice/status")
    assert response.status_code == 200
    body = response.get_json()
    assert body["server_stt"] is False
    assert body["tts"] in {"browser", "edge"}


def test_transcribe_route_needs_a_file(client, no_key):
    _login(client)
    response = client.post("/api/voice/transcribe", data={})
    assert response.status_code == 400
    assert response.get_json()["field"] == "audio"


def test_transcribe_route_rejects_a_wrong_type(client, no_key):
    _login(client)
    response = client.post(
        "/api/voice/transcribe",
        data={"audio": (Path(__file__).open("rb"), "note.txt")},
        content_type="multipart/form-data",
    )
    assert response.status_code in (415, 400)


def test_transcribe_route_is_503_without_a_key(client, no_key):
    import io

    _login(client)
    response = client.post(
        "/api/voice/transcribe",
        data={"audio": (io.BytesIO(b"fake-audio"), "clip.webm", "audio/webm")},
        content_type="multipart/form-data",
    )
    assert response.status_code == 503
    body = response.get_json()
    assert body["unavailable"] is True
    assert "GEMINI_API_KEY" in body["error"]


def test_route_never_echoes_the_exception_detail(client, no_key, monkeypatch):
    """CodeQL flagged this: a provider body must not reach the caller.

    The detail can hold a response body or an upstream URL, so the route answers
    with the vetted `public` sentence and keeps the rest in the log.
    """
    import io

    _login(client)

    def _boom(*args, **kwargs):
        raise voicemod.VoiceUnavailable(
            "upstream body: {\"internal\": \"do-not-leak\"}", public="safe message"
        )

    monkeypatch.setattr(voicemod, "transcribe", _boom)
    response = client.post(
        "/api/voice/transcribe",
        data={"audio": (io.BytesIO(b"fake-audio"), "clip.webm", "audio/webm")},
        content_type="multipart/form-data",
    )
    assert response.status_code == 503
    body = response.get_json()
    assert body["error"] == "safe message"
    assert "do-not-leak" not in response.get_data(as_text=True)


def test_transcribe_route_caps_the_upload(client, no_key, monkeypatch):
    import io

    _login(client)
    monkeypatch.setattr(voicemod, "MAX_AUDIO_BYTES", 8)
    response = client.post(
        "/api/voice/transcribe",
        data={"audio": (io.BytesIO(b"x" * 64), "clip.webm", "audio/webm")},
        content_type="multipart/form-data",
    )
    assert response.status_code == 413


# ----------------------------------------------------------------- page contract
def test_page_loads_the_voice_script():
    html = TEMPLATE.read_text()
    assert "js/voice-live.js" in html
    assert SCRIPT.exists()


def test_page_handles_a_401():
    """Every page that posts to /api/chat must send an expired session to login."""
    script = SCRIPT.read_text()
    assert "/login" in script
    assert "401" in script


def test_page_has_barge_in_and_hands_free():
    script = SCRIPT.read_text()
    assert "speechSynthesis.cancel()" in script, "barge-in must stop the voice"
    assert "handsFree" in script
    assert "startListening" in script and "speak(" in script


def test_page_does_not_hardcode_a_model_name():
    """The engine line is read from /api/voice/status, never written by hand."""
    html = TEMPLATE.read_text()
    for model in ("llama", "gpt-oss", "whisper-", "gemini", "mistral"):
        assert model not in html.lower(), f"hardcoded model name in voice.html: {model}"
    assert "/api/voice/status" in SCRIPT.read_text()


def test_page_uses_palette_tokens_not_raw_colours():
    """A raw accent hex in a template drifts from the palette on the next change."""
    html = TEMPLATE.read_text().lower()
    for raw in ("#c6ff3d", "#ff3b30", "#a855f7", "#00ff00", "#0f0"):
        assert raw not in html, f"raw colour {raw} in voice.html; use a token"


def test_script_uses_the_browser_voice_by_default():
    script = SCRIPT.read_text()
    assert "speechSynthesis" in script
    assert "SpeechRecognition" in script
    assert "/api/voice/transcribe" in script, "the no-recognition fallback must exist"


# ------------------------------------------------------------ the spoken reply
# A voice turn is heard once and cannot be re-read, so it is written for the ear
# and streamed a sentence at a time. These tests pin both halves: the prompt
# asks for speech, and the route really streams rather than answering in one
# blob.
def test_the_voice_prompt_asks_for_speech_not_a_document():
    prompt = voicemod.VOICE_SYSTEM_PROMPT.lower()
    assert "out loud" in prompt
    assert "heard, not read" in prompt
    assert "one short sentence" in prompt
    assert "no markdown" in prompt
    assert "prompt" in prompt, "it must still forbid mentioning the prompt"


def test_stream_reply_emits_deltas_from_a_gemini_stream(monkeypatch):
    sse = [
        'data: {"candidates":[{"content":{"parts":[{"text":"Namaste. "}]}}]}',
        'data: {"candidates":[{"content":{"parts":[{"text":"Main GLUTEN hoon."}]}}]}',
    ]

    class _Stream:
        status_code = 200

        def iter_lines(self):
            return iter(sse)

        def read(self):
            return b""

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    class _Client:
        def stream(self, method, url, headers=None, json=None):
            assert "streamGenerateContent" in url
            assert json["systemInstruction"]["parts"][0]["text"] == voicemod.VOICE_SYSTEM_PROMPT
            return _Stream()

    events = list(voicemod.stream_reply("Tum kaun ho?", api_key="k", client=_Client()))
    deltas = [v for k, v in events if k == "delta"]
    assert "".join(deltas) == "Namaste. Main GLUTEN hoon."
    assert events[-1][0] == "meta"
    assert events[-1][1]["provider"] == "gemini"


def test_stream_reply_falls_back_to_the_chain_when_the_stream_yields_nothing(monkeypatch):
    class _Dead:
        status_code = 500

        def read(self):
            return b""

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    class _Client:
        def stream(self, *a, **kw):
            return _Dead()

    monkeypatch.setattr(
        voicemod, "_chain_reply",
        lambda message, history, owner_name=None: ("Poore jawab ek saath.", "groq", "gpt-oss-20b"),
    )
    # Not a greeting: greetings are answered in code and never reach a provider.
    events = list(voicemod.stream_reply("mausam kaisa hai", api_key="k", client=_Client()))
    assert [v for k, v in events if k == "delta"] == ["Poore jawab ek saath."]
    assert events[-1][1]["provider"] == "groq"


def test_stream_reply_reports_a_vetted_sentence_when_everything_fails(monkeypatch):
    def boom(message, history, owner_name=None):
        raise voicemod.VoiceUnavailable("upstream 500 body with a key sk-live-123")

    monkeypatch.setattr(voicemod, "_chain_reply", boom)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    events = list(voicemod.stream_reply("mausam kaisa hai", api_key=""))
    assert events == [("error", voicemod.DEFAULT_UNAVAILABLE)]


def test_voice_chat_requires_login(client):
    response = client.post("/api/voice/chat", json={"message": "hi"})
    assert response.status_code == 401


def test_voice_chat_rejects_an_empty_message(client, no_key):
    _login(client)
    response = client.post("/api/voice/chat", json={"message": "   "})
    assert response.status_code == 400


def test_voice_chat_streams_server_sent_events(client, no_key, monkeypatch):
    def fake(message, history=None, **kwargs):
        yield "delta", "Namaste. "
        yield "delta", "Main GLUTEN hoon."
        yield "meta", {"provider": "gemini", "model": "gemini-2.5-flash"}

    monkeypatch.setattr(voicemod, "stream_reply", fake)
    _login(client)
    response = client.post("/api/voice/chat", json={"message": "Tum kaun ho?"})
    assert response.status_code == 200
    assert response.mimetype == "text/event-stream"
    body = response.get_data(as_text=True)
    assert 'data: {"delta": "Namaste. "}' in body
    assert '"done": true' in body
    assert '"provider": "gemini"' in body


def test_voice_chat_never_echoes_an_exception_detail(client, no_key, monkeypatch):
    def exploding(message, history=None, **kwargs):
        yield "delta", "kuch "
        raise RuntimeError("upstream said: key sk-live-abcdef rejected")

    monkeypatch.setattr(voicemod, "stream_reply", exploding)
    _login(client)
    body = client.post("/api/voice/chat", json={"message": "hi"}).get_data(as_text=True)
    assert "sk-live-abcdef" not in body
    assert voicemod.DEFAULT_UNAVAILABLE in body


def test_the_page_streams_instead_of_waiting_for_the_whole_reply():
    script = SCRIPT.read_text()
    assert "/api/voice/chat" in script
    assert "function readStream" in script
    assert "function takeSentences" in script
    # The whole-reply path stays as a fallback, it must not be the only one.
    assert "/api/chat" in script
    assert "speaker.push" in script


def test_the_page_has_no_regex_lookbehind():
    """Safari before 16.4 throws on lookbehind while parsing, which would take
    the whole script down on the browser that depends on the server path."""
    script = SCRIPT.read_text()
    assert "(?<=" not in script
    assert "(?<!" not in script

"""A configured voice provider is not a provider that answers.

The preview Gemini voice took 47.7 seconds to speak five words from the Space,
while the timeout was 35 seconds: every spoken reply timed out, the route
returned 503, and the page silently used the device voice — which is why "voice
sahi se nahi aata". A configured key had been reported as "available" the whole
time.

The fix is a fallback across providers, with a cooldown so a provider that just
failed is not tried (and paid for) on every request.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from genesis_protocol.integrations import neural_voice as nv


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    nv.reset_failure_memory()
    nv._CACHE.clear()
    monkeypatch.setattr(nv, "_gemini_available", lambda: True)
    monkeypatch.setattr(nv, "_edge_available", lambda: True)
    monkeypatch.delenv("GLUTEN_GEMINI_TTS_TIMEOUT", raising=False)
    monkeypatch.delenv("GLUTEN_PREFER_GEMINI_TTS", raising=False)
    monkeypatch.delenv("GLUTEN_TTS_COOLDOWN", raising=False)
    yield
    nv.reset_failure_memory()


def test_a_gemini_timeout_falls_back_to_edge(monkeypatch):
    calls = {"gemini": 0}

    def slow(_text, rate=1.0):
        calls["gemini"] += 1
        raise TimeoutError("timed out")

    monkeypatch.setattr(nv, "_gemini_synthesize", slow)
    monkeypatch.setattr(nv, "_edge_synthesize", lambda text, voice, rate=1.0: b"mp3-bytes")

    audio, mime, spoken_by = nv.synthesize_audio("Namaste", voice=nv.GEMINI_VOICE_ID)
    assert audio == b"mp3-bytes"
    assert mime == "audio/mpeg"
    assert spoken_by == nv.DEFAULT_VOICE
    assert calls["gemini"] == 1


def test_a_working_gemini_voice_is_still_preferred(monkeypatch):
    monkeypatch.setattr(nv, "_gemini_synthesize", lambda text, rate=1.0: b"wav-bytes")
    monkeypatch.setattr(nv, "_edge_synthesize",
                        lambda *a, **k: pytest.fail("edge should not be used"))
    audio, mime, spoken_by = nv.synthesize_audio("Namaste", voice=nv.GEMINI_VOICE_ID)
    assert audio == b"wav-bytes"
    assert mime == "audio/wav"
    assert spoken_by == nv.GEMINI_VOICE_ID


def test_an_edge_failure_falls_back_to_gemini(monkeypatch):
    monkeypatch.setattr(nv, "_edge_synthesize",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("edge down")))
    monkeypatch.setattr(nv, "_gemini_synthesize", lambda text, rate=1.0: b"wav-bytes")
    audio, mime, spoken_by = nv.synthesize_audio("Namaste", voice=nv.DEFAULT_VOICE)
    assert audio == b"wav-bytes"
    assert mime == "audio/wav"
    assert spoken_by == nv.GEMINI_VOICE_ID


def test_both_providers_failing_raises_for_the_device_fallback(monkeypatch):
    monkeypatch.setattr(nv, "_gemini_synthesize",
                        lambda *a, **k: (_ for _ in ()).throw(TimeoutError("slow")))
    monkeypatch.setattr(nv, "_edge_synthesize",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("edge down")))
    with pytest.raises(nv.NeuralVoiceUnavailable):
        nv.synthesize_audio("Namaste")
    assert set(nv.failing_providers()) == {"gemini", "edge"}


def test_a_failed_provider_is_skipped_next_time(monkeypatch):
    calls = {"gemini": 0}

    def slow(_text, rate=1.0):
        calls["gemini"] += 1
        raise TimeoutError("timed out")

    monkeypatch.setattr(nv, "_gemini_synthesize", slow)
    monkeypatch.setattr(nv, "_edge_synthesize", lambda text, voice, rate=1.0: b"mp3")

    nv.synthesize_audio("pehla", voice=nv.GEMINI_VOICE_ID)
    nv.synthesize_audio("doosra", voice=nv.GEMINI_VOICE_ID)
    assert calls["gemini"] == 1, "a known-failing provider must not be retried every time"
    assert nv.provider_failing("gemini")


def test_the_cooldown_expires(monkeypatch):
    monkeypatch.setenv("GLUTEN_TTS_COOLDOWN", "0")
    monkeypatch.setattr(nv, "_gemini_synthesize",
                        lambda *a, **k: (_ for _ in ()).throw(TimeoutError("slow")))
    monkeypatch.setattr(nv, "_edge_synthesize", lambda text, voice, rate=1.0: b"mp3")
    nv.synthesize_audio("pehla", voice=nv.GEMINI_VOICE_ID)
    assert not nv.provider_failing("gemini")


def test_the_fast_engine_is_the_default(monkeypatch):
    """Gemini took 47.7s per sentence; Edge answers in about a second."""
    assert nv.preferred_voice() == nv.DEFAULT_VOICE
    monkeypatch.setenv("GLUTEN_PREFER_GEMINI_TTS", "1")
    assert nv.preferred_voice() == nv.GEMINI_VOICE_ID


def test_preferred_voice_moves_off_a_failing_provider(monkeypatch):
    monkeypatch.setenv("GLUTEN_PREFER_GEMINI_TTS", "1")
    assert nv.preferred_voice() == nv.GEMINI_VOICE_ID
    monkeypatch.setattr(nv, "_gemini_synthesize",
                        lambda *a, **k: (_ for _ in ()).throw(TimeoutError("slow")))
    monkeypatch.setattr(nv, "_edge_synthesize", lambda text, voice, rate=1.0: b"mp3")
    nv.synthesize_audio("Namaste", voice=nv.GEMINI_VOICE_ID)
    assert nv.preferred_voice() == nv.DEFAULT_VOICE


def test_status_does_not_name_a_failing_provider(monkeypatch):
    monkeypatch.setattr(nv, "_gemini_synthesize",
                        lambda *a, **k: (_ for _ in ()).throw(TimeoutError("slow")))
    monkeypatch.setattr(nv, "_edge_synthesize", lambda text, voice, rate=1.0: b"mp3")
    nv.synthesize_audio("Namaste", voice=nv.GEMINI_VOICE_ID)
    report = nv.status()
    assert "gemini" in report["failing"]
    assert report["provider"] == "edge"
    assert report["default"] != nv.GEMINI_VOICE_ID


def test_the_gemini_timeout_is_short_and_configurable(monkeypatch):
    assert nv._gemini_timeout() == nv.DEFAULT_GEMINI_TIMEOUT
    assert nv.DEFAULT_GEMINI_TIMEOUT <= 15, "a browser will not wait for a 47s synthesis"
    monkeypatch.setenv("GLUTEN_GEMINI_TTS_TIMEOUT", "3")
    assert nv._gemini_timeout() == 3.0
    monkeypatch.setenv("GLUTEN_GEMINI_TTS_TIMEOUT", "not-a-number")
    assert nv._gemini_timeout() == nv.DEFAULT_GEMINI_TIMEOUT


def test_the_route_reports_the_mime_of_the_voice_that_spoke(monkeypatch):
    """A WAV label on MP3 bytes is a silent failure in the browser."""
    from web import app as appmod

    appmod.app.config["TESTING"] = True
    monkeypatch.setattr(nv, "_gemini_synthesize",
                        lambda *a, **k: (_ for _ in ()).throw(TimeoutError("slow")))
    monkeypatch.setattr(nv, "_edge_synthesize", lambda text, voice, rate=1.0: b"mp3-bytes")
    monkeypatch.setattr(appmod, "_tts_allowed", lambda _uid: True)

    with appmod.app.test_client() as client:
        with client.session_transaction() as sess:
            sess["user_id"] = 1
            sess["username"] = "tester"
        resp = client.post("/api/voice/tts", json={"text": "Namaste",
                                                  "voice": nv.GEMINI_VOICE_ID})
    assert resp.status_code == 200
    assert resp.mimetype == "audio/mpeg"
    assert resp.headers.get("X-Voice-Used") == nv.DEFAULT_VOICE

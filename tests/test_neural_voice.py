"""A human-sounding voice, chosen by measurement rather than by taste.

The device voice was the weakest part of the console: on Android the Hinglish
reply came out as a flat announcement. The free neural voices fix that, and the
choice of which one to default to was decided by making each candidate speak
Latin-script Hinglish and transcribing the audio back with Gemini. The voice
whose output came back as Devanagari (i.e. it sounded like real Hindi) wins:

    said : Haan boliye, main GLUTEN hoon.
    en-IN-NeerjaNeural  -> "हाँ, बोलिए, मैं ग्लूटन हूँ।"
    hi-IN-SwaraNeural   -> "haan boliye mein gluten hoon"
    hi-IN-MadhurNeural  -> "Haan boliye, main Newton hoon"     (GLUTEN misread)
    en-IN-PrabhatNeural -> "Ha boliye main gluten hu"          (n dropped)

These tests pin the parts that must not regress: the default, the honest
availability report, the guards, and the fact that a failure here never costs
the answer.
"""

import re
from pathlib import Path

import pytest

from genesis_protocol.integrations import neural_voice as nv

ROOT = Path(__file__).parent.parent
JS = (ROOT / "web" / "static" / "js" / "voice-live.js").read_text()


def test_the_default_is_the_voice_that_sounded_like_hindi():
    assert nv.DEFAULT_VOICE == "en-IN-NeerjaNeural"
    assert nv.DEFAULT_VOICE in nv.VOICES


def test_every_advertised_voice_is_one_of_the_measured_four():
    assert set(nv.VOICES) == {
        "en-IN-NeerjaNeural", "hi-IN-SwaraNeural",
        "en-IN-PrabhatNeural", "hi-IN-MadhurNeural",
    }
    for name, meta in nv.VOICES.items():
        assert meta["label"] and meta["lang"], name


def test_status_never_advertises_a_voice_it_cannot_produce(monkeypatch):
    monkeypatch.setattr(nv, "available", lambda: False)
    status = nv.status()
    assert status["available"] is False
    assert status["voices"] == []
    assert status["default"] is None

    monkeypatch.setattr(nv, "available", lambda: True)
    status = nv.status()
    assert status["available"] is True
    assert status["default"] == nv.DEFAULT_VOICE
    assert len(status["voices"]) == len(nv.VOICES)


def test_empty_text_is_refused_rather_than_spoken():
    with pytest.raises(nv.NeuralVoiceUnavailable):
        nv.synthesize("   ")


def test_text_is_capped_so_one_turn_cannot_blow_the_budget():
    assert nv.MAX_CHARS == 600
    assert len(nv._clean("a" * 5000)) == nv.MAX_CHARS


def test_markup_is_stripped_before_it_is_read_out():
    assert nv._clean("**bold** and `code`") == "bold and code"


def test_the_speed_control_reaches_the_voice():
    assert nv._rate_percent(1.0) == "+0%"
    assert nv._rate_percent(0.9) == "-10%"
    assert nv._rate_percent(1.15) == "+15%"
    # Out-of-range values are clamped, not passed through.
    assert nv._rate_percent(9) == "+30%"
    assert nv._rate_percent(0.1) == "-30%"


def test_an_unknown_voice_falls_back_to_the_default(monkeypatch):
    calls = {}

    class FakeCommunicate:
        def __init__(self, text, voice, rate=None):
            calls["voice"] = voice
            calls["rate"] = rate

        async def stream(self):
            yield {"type": "audio", "data": b"mp3"}

    class FakeEdge:
        Communicate = FakeCommunicate

    monkeypatch.setattr(nv, "_edge", lambda: FakeEdge)
    monkeypatch.setattr(nv, "_cache_get", lambda *a: None)
    monkeypatch.setattr(nv, "_cache_put", lambda *a: None)

    assert nv.synthesize("hello", voice="nonsense-voice") == b"mp3"
    assert calls["voice"] == nv.DEFAULT_VOICE


def test_the_page_plays_the_natural_voice_and_falls_back_to_the_device():
    assert "function playNeural(" in JS
    assert "useNeural()" in JS
    # A failed clip must not cost the answer.
    assert "neuralBroken = true;" in JS
    assert "return speakWithDevice(chunk);" in JS
    # The engine line must say what will actually speak.
    assert "natural voice (server)" in JS


def test_the_voice_choice_survives_a_reload():
    assert "gluten-voice" in JS
    assert "rememberVoice()" in JS

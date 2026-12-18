"""Singing: a real melody, and no claim larger than the audio.

The owner heard that AI sings now, and it does - with a music model. The voice
this app already used is a speech synthesiser: one global pitch shift per
request, each request padded, so stitching shifted words gives gaps and a
wandering contour, not a melody. Gemini's TTS takes a style instruction and,
asked to sing, holds quantised notes (that is measured in the live check below).

What these tests protect:

* the WAV we hand a browser is a valid, playable file;
* no key, a provider error, or an empty answer fails with a sentence a user may
  read - never with a raw provider error, which can carry a key or a path;
* "gaana sunao" is a song request and "gaana kaisa hai" is not;
* the route answers with audio, or refuses honestly - it never returns silence
  dressed up as success.
"""

import base64
import io
import json
import os
import wave

import pytest

from genesis_protocol.integrations import singing, voice_commands as vc


def _wav_seconds(data: bytes) -> float:
    with wave.open(io.BytesIO(data), "rb") as handle:
        return handle.getnframes() / handle.getframerate()


# --------------------------------------------------------------- the audio
def test_pcm_is_wrapped_in_a_playable_wav():
    pcm = b"\x00\x01" * 24000          # one second of silence at 24 kHz
    wav = singing.pcm_to_wav(pcm)
    assert wav[:4] == b"RIFF" and wav[8:12] == b"WAVE"
    with wave.open(io.BytesIO(wav), "rb") as handle:
        assert handle.getnchannels() == 1
        assert handle.getsampwidth() == 2
        assert handle.getframerate() == 24000
        assert handle.getnframes() == 24000
    assert round(_wav_seconds(wav), 2) == 1.0


def test_no_key_means_no_song_and_says_so(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert singing.is_configured() is False
    with pytest.raises(singing.SingingUnavailable) as caught:
        singing.sing("do line")
    assert "quota" in str(caught.value) or "key" in str(caught.value)


def test_empty_lyrics_are_refused_before_any_call(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    with pytest.raises(singing.SingingUnavailable):
        singing.sing("   ")


def test_a_provider_failure_is_reported_without_leaking_it(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "super-secret-key")

    class Boom(Exception):
        pass

    def explode(*args, **kwargs):
        raise Boom("key super-secret-key rejected at /internal/path")

    monkeypatch.setattr(singing.urllib.request, "urlopen", explode)
    with pytest.raises(singing.SingingUnavailable) as caught:
        singing.sing("do line")
    message = str(caught.value)
    assert "super-secret-key" not in message
    assert "/internal/path" not in message


def test_a_response_without_audio_is_not_success(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")

    class Empty:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return b"{}"

    monkeypatch.setattr(singing.urllib.request, "urlopen", lambda *a, **k: Empty())
    with pytest.raises(singing.SingingUnavailable):
        singing.sing("do line")


# --------------------------------------------------------------- the grammar
@pytest.mark.parametrize("said", [
    "gaana sunao",
    "ek geet sunao",
    "mujhe gaana sunao zara",
    "sing",
    # The phrasings that used to slip past the grammar and reach the model,
    # which then refused - because its prompt said it could not sing.
    "ek geet suna do",
    "gaana gaa do",
    "ga kar sunao",
    "geet gaa ke sunao",
    "tum gaana gaa sakte ho",
    "song sunao",
    "gaana banao",
])
def test_a_song_request_is_understood(said):
    assert vc.parse(said).kind == vc.SING


@pytest.mark.parametrize("said", [
    "gaana kaisa hai",
    "gaana banane me kya lagta hai",
    "tum kaise ho",
])
def test_questions_about_singing_are_not_song_requests(said):
    assert vc.parse(said).kind == vc.NONE


def test_a_song_request_can_carry_a_topic():
    intent = vc.parse("gaana sunao mere dost par")
    assert intent.kind == vc.SING
    assert intent.arg == "mere dost par"


@pytest.mark.parametrize("said", [
    "tum gaana gaa sakte ho",
    "gaana gaa do",
    "ek geet suna do",
    "ga kar sunao",
    "geet gaa ke sunao",
    "gaana gaa kar sunao",
    "sing a song",
])
def test_polite_scaffolding_is_not_mistaken_for_a_topic(said):
    """"sakte ho" and "gaa do" ask for a song; they are not its subject."""
    assert vc.parse(said).arg == ""


# --------------------------------------------------------------- the route
@pytest.fixture()
def client(tmp_path, monkeypatch):
    import web.app as webapp

    monkeypatch.setattr(webapp, '_is_owner', lambda uid: int(uid) == 7)
    webapp.app.config['TESTING'] = True
    with webapp.app.test_client() as c:
        with c.session_transaction() as sess:
            sess['user_id'] = 7
            sess['role'] = 'admin'
        yield c


def test_the_route_returns_audio_and_the_words(client, monkeypatch):
    wav = singing.pcm_to_wav(b"\x00\x01" * 24000)

    monkeypatch.setattr('web.app._sing_lyrics', lambda topic: "line one\nline two")
    monkeypatch.setattr(singing, "sing", lambda lyrics, **kw: wav)

    body = json.loads(client.post('/api/voice/sing', json={'topic': 'dost'}).data)
    assert body['ok'] is True
    assert body['lyrics'] == "line one\nline two"
    assert base64.b64decode(body['audio']) == wav
    assert body['mime'] == 'audio/wav'


def test_the_route_refuses_honestly_when_it_cannot_sing(client, monkeypatch):
    monkeypatch.setattr('web.app._sing_lyrics', lambda topic: "line one")

    def nope(lyrics, **kw):
        raise singing.SingingUnavailable(singing.UNAVAILABLE)

    monkeypatch.setattr(singing, "sing", nope)
    response = client.post('/api/voice/sing', json={'topic': ''})
    assert response.status_code == 503
    body = json.loads(response.data)
    assert body['ok'] is False
    assert body['error'] == singing.UNAVAILABLE
    assert 'audio' not in body


def test_a_song_turn_is_handled_by_the_command_layer(client, monkeypatch):
    monkeypatch.setattr('web.app._sing_lyrics', lambda topic: "line one")
    body = json.loads(client.post('/api/voice/command', json={'text': 'gaana sunao'}).data)
    assert body['handled'] is True
    assert body['kind'] == vc.SING


# ------------------------------------------------------- the real thing, opt-in
@pytest.mark.skipif(
    os.environ.get("GLUTEN_SINGING_LIVE") != "1" or not os.environ.get("GEMINI_API_KEY"),
    reason="live singing check: set GLUTEN_SINGING_LIVE=1 and a key",
)
def test_live_song_holds_notes_rather_than_gliding():
    """Speech glides; singing holds a pitch. Measure, do not assume."""
    import numpy as np

    wav = singing.sing("Gluten ka gaana, suno sabhi, main tumhara dost hoon.")
    with wave.open(io.BytesIO(wav), "rb") as handle:
        rate = handle.getframerate()
        samples = np.frombuffer(handle.readframes(handle.getnframes()), dtype="<i2")

    x = samples.astype(np.float32) / 32768
    win = int(rate * 0.1)

    def f0(seg):
        seg = seg - seg.mean()
        if np.abs(seg).max() < 0.02:
            return 0.0
        corr = np.correlate(seg, seg, "full")[len(seg) - 1:]
        lo, hi = int(rate / 700), int(rate / 70)
        peak = lo + int(np.argmax(corr[lo:hi]))
        return rate / peak if peak else 0.0

    track = [f0(x[i:i + win]) for i in range(0, len(x) - win, win)]
    voiced = [f for f in track if f]
    assert len(voiced) > 20, "the clip should be mostly voiced"

    # A held note is a run of neighbouring frames at the same pitch.
    longest, run = 1, 1
    for a, b in zip(track, track[1:]):
        if a and b and abs(a - b) < 4:
            run += 1
            longest = max(longest, run)
        else:
            run = 1
    assert longest >= 5, f"no sustained note found (longest run {longest} frames)"
    assert len({round(f) for f in voiced}) >= 3, "a melody needs more than one pitch"


def test_a_repeated_song_is_not_sung_twice(client, monkeypatch):
    wav = singing.pcm_to_wav(b"\x00\x01" * 24000)
    calls = {"n": 0}

    def once(lyrics, **kw):
        calls["n"] += 1
        return wav

    monkeypatch.setattr('web.app._sing_lyrics', lambda topic: "line one")
    monkeypatch.setattr(singing, "sing", once)
    import web.app as webapp

    webapp._SONG_CACHE.clear()
    first = json.loads(client.post('/api/voice/sing', json={'topic': 'chai'}).data)
    second = json.loads(client.post('/api/voice/sing', json={'topic': 'chai'}).data)
    assert first['audio'] == second['audio']
    assert calls["n"] == 1, "the second request should come from the cache"


def test_a_response_is_read_wherever_the_text_lives():
    """AIResponse carries `content`; reading only `text` made every reply empty."""
    import web.app as webapp

    class Response:
        content = "two lines"
        text = None

    class Result:
        response = Response()

    assert webapp._response_text(Result()) == "two lines"
    assert webapp._response_text(object()) == ""


def test_no_prompt_claims_it_cannot_sing():
    """Both surfaces were told it cannot sing - the chat one after it could."""
    from genesis_protocol.integrations import voice
    import genesis_protocol.ai.agent as agent_module

    spoken = voice.system_prompt("Aakash").lower()
    assert "cannot sing" not in spoken

    source = agent_module.__file__
    with open(source, encoding="utf-8") as handle:
        text = handle.read().lower()
    assert "cannot sing" not in text
    assert "gaana sunao" in text


def test_the_scaffold_set_is_one_set_not_a_smuggled_word():
    """A missing comma once joined two strings into "liysunao" and leaked it."""
    from genesis_protocol.integrations import voice_commands as module

    for word in ("sunao", "sunaao", "suna", "suno", "gaa", "sing", "liye"):
        assert word in module._SCAFFOLD
    for word in module._SCAFFOLD:
        assert " " not in word and len(word) < 12, word


@pytest.mark.parametrize("raw,clean", [
    ("M Mummy ka pyaar,\nKhilti hai bahaar.", "Mummy ka pyaar\nKhilti hai bahaar."),
    ('"Jhoom ke badal aaye"\n- Dil ye mera gaaye', "Jhoom ke badal aaye\nDil ye mera gaaye"),
    ("**Lyrics:**\nSubah ki kiran\nPyaali mein chai", "Subah ki kiran\nPyaali mein chai"),
    ("Title: Barsaat\nRimjhim barse", "Barsaat\nRimjhim barse"),
])
def test_the_model_scraps_are_not_sung(raw, clean):
    """A live reply was "M Mummy ka pyaar" - that stray letter gets sung."""
    import web.app as webapp

    assert webapp._clean_lyrics(raw) == clean


def test_only_two_lines_are_sung():
    import web.app as webapp

    assert webapp._clean_lyrics("one\ntwo\nthree\nfour").count("\n") == 1

"""A spoken turn must be answered even when the browser never marks it final.

Reported live: on a phone, tapping Talk and saying "hello hello 1 2 3 hello"
produced no reply at all. The server was healthy - `/api/voice/chat` streamed a
gemini-2.5-flash answer for the same text - so the turn was lost on the device.

Cause: Chrome on Android delivers *interim* results and then ends the session
without ever marking a result final (and `continuous = true` is unreliable
there). The page only submitted on a final result, so nothing was ever sent and
nothing ever came back. There was also no way to ask a question when the mic
path failed.

These tests pin the three things that close that hole.
"""

import re
from pathlib import Path

from web.app import app

ROOT = Path(__file__).parent.parent
JS = (ROOT / "web" / "static" / "js" / "voice-live.js").read_text()
PAGE = (ROOT / "web" / "templates" / "voice.html").read_text()


def _routes() -> set:
    return {str(r) for r in app.url_map.iter_rules()}


def test_an_interim_only_turn_is_still_submitted():
    # The transcript of the open turn is remembered...
    assert re.search(r"if \(interim\) \{\s*heard = interim;", JS)
    # ...and onend submits it when nothing final arrived.
    onend = JS.split("rec.onend = function () {", 1)[1].split("\n        };", 1)[0]
    assert "!turnSubmitted" in onend, "onend must not assume a final result arrived"
    assert "heard.trim()" in onend
    assert "submit(text)" in onend


def test_a_final_result_is_not_submitted_twice():
    assert "turnSubmitted = true;" in JS
    onend = JS.split("rec.onend = function () {", 1)[1].split("\n        };", 1)[0]
    assert "turnSubmitted" in onend


def test_mobile_is_not_asked_for_a_continuous_session():
    # Chrome on Android ends the session after the first pause whatever
    # `continuous` says; asking for the non-continuous mode is the reliable one.
    assert "pointer: coarse" in JS
    assert "rec.continuous = !coarse;" in JS


def test_an_unreachable_speech_service_falls_back_to_server_transcription():
    # network / service-not-allowed / language-not-supported mean the API exists
    # but cannot work here. Dead-ending the turn is what left the user silent.
    error = JS.split("rec.onerror = function (event) {", 1)[1].split("\n        };", 1)[0]
    for code in ("network", "service-not-allowed", "language-not-supported"):
        assert code in error, code
    assert "srBroken = true;" in error
    assert "startRecorder();" in error


def test_a_refused_microphone_says_what_to_do():
    error = JS.split("rec.onerror = function (event) {", 1)[1].split("\n        };", 1)[0]
    assert "not-allowed" in error
    assert "type below" in error, "a refusal must offer the typed path"


def test_the_page_always_offers_a_typed_path():
    assert 'id="vzType"' in PAGE
    assert 'id="vzTypeInput"' in PAGE
    assert "els.typeForm.addEventListener('submit'" in JS
    assert "submit(text);" in JS.split("els.typeForm.addEventListener", 1)[1]


def test_the_voice_endpoints_exist():
    routes = _routes()
    for route in ("/api/voice/chat", "/api/voice/transcribe", "/api/voice/status"):
        assert route in routes, route


# ---------------------------------------------------------------------------
# The microphone is exclusive, and a silent recogniser must not blink forever.
#
# Reported live: "mic on off on off bar bar, par GLUTEN tak awaaz nahi ja rahi".
# The page opened its own getUserMedia stream (for the orb level meter) and kept
# it open, then started SpeechRecognition on top of it. On Android the
# recogniser cannot get the device, so it failed with audio-capture, ended, and
# hands-free restarted it - the indicator blinked and nothing was transcribed.
# ---------------------------------------------------------------------------
def test_the_recogniser_gets_the_microphone_to_itself():
    start = JS.split("function startListening() {", 1)[1].split("\n        var rec = new SR();", 1)[0]
    assert "releaseMic();" in start, "the page's own stream must be closed before rec.start()"


def test_the_microphone_is_released_when_listening_stops():
    stop = JS.split("function stopListening() {", 1)[1].split("\n    }", 1)[0]
    assert "releaseMic();" in stop
    release = JS.split("function releaseMic() {", 1)[1].split("\n    }", 1)[0]
    assert "track.stop()" in release
    assert "audioCtx.close()" in release


def test_talk_does_not_open_the_microphone_before_recognising():
    talk = JS.split("function toggleTalk() {", 1)[1].split("\n    }", 1)[0]
    assert "openMic()" not in talk, "opening the mic first is what broke recognition"
    assert "startListening();" in talk


def test_a_busy_microphone_is_retried_once_before_giving_up():
    handler = JS.split("rec.onerror = function (event) {", 1)[1].split("\n        };", 1)[0]
    assert "event.error === 'audio-capture' && !captureRetried" in handler
    assert "releaseMic();" in handler


def test_a_silent_recogniser_stops_instead_of_blinking_the_microphone():
    onend = JS.split("rec.onend = function () {", 1)[1].split("\n        };", 1)[0]
    assert "emptyRuns >= 4" in onend
    assert "handsFree = false;" in onend, "it must stop trying by itself"
    assert "type karo" in onend, "and say what the user can do instead"
    assert "!document.hidden" in onend, "never restart while the tab is hidden"


def test_the_assistant_does_not_answer_its_own_echo():
    # Hands-free listens again the moment the reply ends, so on a speaker the
    # microphone can pick up that reply and send it back as if the user said it.
    assert re.search(r"function echoOfReply\(text\)", JS)
    assert "if (echoOfReply(text)) return;" in JS, "every submit path must check"
    assert "lastSpoken = shown;" in JS, "the reply text is what gets compared"
    assert "Date.now() - lastSpokenAt > 8000" in JS, "a stale reply must not swallow new speech"

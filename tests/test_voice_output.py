"""What the assistant says about itself, and how its voice is chosen.

Two reports from the same session:

* asked in chat whether it had a voice, GLUTEN answered **no** - while a working
  voice console sat one tap away. The chat prompt never mentioned it, so the
  model answered from nothing.
* the voice was "better, but still needs work". The page took the first voice
  the browser listed for the language, which is often the oldest one, and spoke
  at 1.03x, which is brisk for Hinglish.
"""

import re
from pathlib import Path

from genesis_protocol.ai import agent as agentmod

ROOT = Path(__file__).parent.parent
JS = (ROOT / "web" / "static" / "js" / "voice-live.js").read_text()
PAGE = (ROOT / "web" / "templates" / "voice.html").read_text()


def _chat_prompt() -> str:
    """The static rules the chat prompt carries, without a live model call."""
    source = Path(agentmod.__file__).read_text()
    return source


def test_the_chat_prompt_says_the_assistant_has_a_voice():
    source = _chat_prompt()
    assert "YOUR OWN CAPABILITIES" in source
    assert "You DO have a voice" in source
    assert "Voice tab" in source


def test_the_chat_prompt_forbids_denying_its_own_voice():
    source = _chat_prompt()
    assert "NEVER claim you are text-only" in source
    assert "that you have no voice" in source


def test_the_best_available_voice_is_chosen_not_the_first():
    assert "QUALITY_VOICE" in JS
    pick = JS.split("function pickVoice(lang) {", 1)[1].split("\n    }", 1)[0]
    # Scored, not first-match: exact language, then engine quality, then cloud.
    assert "bestScore" in pick
    assert "v.localService === false" in pick, "cloud voices are the good ones on Android"
    assert "QUALITY_VOICE.test" in pick


def test_the_rate_is_calm_and_the_user_can_change_it():
    assert "u.rate = speechRate();" in JS
    assert "u.pitch = 1;" in JS
    assert re.search(r"function speechRate\(\)", JS)
    # The old fixed rate was brisk.
    assert "u.rate = 1.03" not in JS
    for value in ('value="0.9"', 'value="1"', 'value="1.15"'):
        assert value in PAGE, value
    assert "gluten-voice-rate" in JS, "the choice has to survive a reload"


def test_the_voice_can_be_previewed_before_it_is_used():
    assert 'id="vzPreview"' in PAGE
    assert "els.preview.addEventListener('click'" in JS
    preview = JS.split("els.preview.addEventListener('click', function () {", 1)[1].split("});", 1)[0]
    assert "speak(" in preview, "a picker you cannot hear is a list of names"

"""The voice console is an assistant, not a chat window that reads its replies.

Reported live: the user typed "hlo" and got back "Hello! How are you, how can I
help you, you can talk to me about AI..." spoken out loud. That is the chatbot
shape: an introduction, an offer of help and a menu of capabilities, delivered
by a voice. Nothing in it answers anything.

Two changes close it:

* a greeting is answered in code, because a greeting is not a request and every
  model answered it with the same introduction;
* everything else is generated against a prompt that names the banned shapes,
  so "kaise madad karun" and "bataiye main kya kar sakta hoon" cannot come back.
"""

import re
from pathlib import Path

from genesis_protocol.integrations import voice

ROOT = Path(__file__).parent.parent
JS = (ROOT / "web" / "static" / "js" / "voice-live.js").read_text()


def _reply(message):
    text, meta = "", {}
    for kind, value in voice.stream_reply(message):
        if kind == "delta":
            text += value
        elif kind == "meta":
            meta = value
        elif kind == "error":
            raise AssertionError(f"greeting reached a provider: {value}")
    return text.strip(), meta


def test_a_greeting_is_answered_in_code_not_by_a_model():
    # No key is configured in the test environment, so any provider call would
    # raise. Answering at all proves the model was never asked.
    for said in ("hlo", "hello", "Hello!", "hi", "namaste", "HLO", "hey"):
        reply, meta = _reply(said)
        assert reply == voice.GREETING_REPLY, (said, reply)
        assert meta.get("provider") == "local", said


def test_how_are_you_gets_a_short_answer_not_an_offer():
    for said in ("kaise ho", "kaise hain", "kya haal hai", "how are you"):
        reply, _meta = _reply(said)
        assert reply == voice.HOW_ARE_YOU_REPLY, (said, reply)


def test_a_greeting_with_a_request_still_reaches_the_model():
    # The fast path must not swallow a real question that opens with a greeting.
    for said in ("hello, delhi ka mausam kaisa hai", "hi 2+2 kitna hai",
                 "namaste mujhe ek poem sunao"):
        assert voice.spoken_greeting(said) is None, said


def test_the_spoken_greeting_is_short_and_offers_nothing():
    for reply in (voice.GREETING_REPLY, voice.HOW_ARE_YOU_REPLY):
        assert len(reply.split()) <= 6, reply
        lowered = reply.lower()
        for banned in ("madad", "help", "sakta hoon", "kar sakta", "pooch sakte"):
            assert banned not in lowered, (reply, banned)


def test_the_prompt_bans_the_chatbot_shapes_by_name():
    prompt = voice.VOICE_SYSTEM_PROMPT.lower()
    for banned in ("how can i help you", "kaise madad karun",
                   "bataiye main aapke liye kya kar sakta hoon",
                   "aap kuch bhi pooch sakte hain", "ai sangh"):
        assert banned in prompt, f"the prompt no longer forbids {banned!r}"
    assert "never end a reply with an offer of help" in prompt


def test_the_prompt_asks_for_speech_not_a_document():
    prompt = voice.VOICE_SYSTEM_PROMPT.lower()
    assert "one short sentence" in prompt
    for shape in ("markdown", "bullet", "emoji"):
        assert shape in prompt, shape


def test_hands_free_is_on_so_it_keeps_listening():
    # Off by default, every turn needed a tap, which is what made it a chat.
    assert re.search(r"var handsFree = true;", JS)
    assert "syncToggles();" in JS.split("function boot()", 1)[1], \
        "the button label must agree with the default"

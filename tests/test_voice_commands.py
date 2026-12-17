"""Ordering by voice, and the rules that keep it from becoming a permission.

The owner wanted to talk and command in the same breath: "is kaam ko OpenHands
ko do", and later "approve" out loud. That is the same work order and the same
approval the Telegram commands produce - one queue, one merge gate.

What these tests protect:

* the grammar reads Hinglish orders and approvals, and leaves ordinary
  conversation alone;
* nothing acts on one utterance - a read-back and an explicit "haan" are
  required, because speech recognition mishears;
* a non-owner is refused, and the refusal is not a permission check the agent
  could satisfy itself;
* the owner is named in the prompt, and a limit (like singing) is stated
  instead of refused flatly.
"""

import json

import pytest

from genesis_protocol.integrations import voice, voice_commands as vc


# --------------------------------------------------------------- the grammar
@pytest.mark.parametrize("said,kind,arg", [
    ("openhands ko do ki login page theek karo", vc.WORK_ORDER, "login page theek karo"),
    ("ye kaam openhands ko de do: voice test likho", vc.WORK_ORDER, "voice test likho"),
    ("login page ka bug theek karo, openhands ko do", vc.WORK_ORDER, "login page ka bug theek karo"),
    ("kaam do ki dashboard pe dark mode lao", vc.WORK_ORDER, "dashboard pe dark mode lao"),
    ("approve 245", vc.APPROVE, "245"),
    ("PR 245 approve karo", vc.APPROVE, "245"),
    ("merge kar do 246", vc.APPROVE, "246"),
    ("reject 245", vc.REJECT, "245"),
    ("merge mat karo 247", vc.REJECT, "247"),
    ("work orders dikhao", vc.LIST_ORDERS, ""),
    ("gaana sunao", vc.SING, ""),
    ("kaunse commands hain", vc.HELP, ""),
])
def test_hinglish_orders_are_understood(said, kind, arg):
    intent = vc.parse(said)
    assert (intent.kind, intent.arg) == (kind, arg)


@pytest.mark.parametrize("said", [
    "tum kaise ho",
    "aaj mausam kaisa hai",
    "main aapki madad kar sakta hoon",
    "do aur do chaar",
    "openhands kya hai",
])
def test_ordinary_conversation_is_not_a_command(said):
    assert vc.parse(said).kind == vc.NONE


def test_a_verb_is_not_a_number():
    # 'do' is Hindi for two and also the verb in "kar do": reading it as a PR
    # number would reject PR 2 on a sentence that never mentioned a number.
    intent = vc.parse("reject kar do")
    assert intent.kind == vc.REJECT
    assert intent.arg == ""


def test_routing_wins_over_the_word_command():
    # "voice command test likho" is work to do, not a question about commands.
    assert vc.parse("openhands ko do ki voice command test likho").kind == vc.WORK_ORDER


def test_only_acting_commands_are_owner_only():
    assert vc.WORK_ORDER in vc.OWNER_ONLY
    assert vc.APPROVE in vc.OWNER_ONLY
    assert vc.REJECT in vc.OWNER_ONLY
    assert vc.LIST_ORDERS not in vc.OWNER_ONLY


def test_confirmation_words_are_narrow():
    assert vc.is_yes("haan") and vc.is_yes("haan bhej do") and vc.is_yes("theek hai")
    assert not vc.is_yes("haan nahi")
    assert vc.is_no("nahi") and vc.is_no("cancel") and vc.is_no("rehne do")
    assert not vc.is_no("haan")


def test_an_approval_is_read_back_with_its_consequence():
    said = vc.readback(vc.Intent(vc.APPROVE, "245", True))
    assert "245" in said
    assert "deploy" in said, "the owner must hear what approving actually does"
    assert "haan" in said


# ------------------------------------------------------------- the endpoint
@pytest.fixture()
def client(tmp_path, monkeypatch):
    import web.app as webapp

    monkeypatch.setattr(webapp, 'TELEGRAM_TASK_QUEUE', str(tmp_path / 'tasks.json'))
    monkeypatch.setattr(webapp, 'TELEGRAM_COMMAND_QUEUE', str(tmp_path / 'cmds.json'))
    monkeypatch.setattr(webapp, '_is_owner', lambda uid: int(uid) == 7)
    monkeypatch.setenv('GLUTEN_OWNER_NAME', 'Aakash')
    webapp.app.config['TESTING'] = True
    with webapp.app.test_client() as c:
        with c.session_transaction() as sess:
            sess['user_id'] = 7
            sess['role'] = 'admin'
        yield c


def _say(client, text):
    return json.loads(client.post('/api/voice/command', json={'text': text}).data)


def test_a_work_order_is_read_back_then_queued(client, tmp_path):
    first = _say(client, "openhands ko do ki login page theek karo")
    assert first['handled'] is True
    assert first['needs_confirmation'] is True
    assert "login page theek karo" in first['reply']
    # Nothing was queued on the strength of one utterance.
    assert not (tmp_path / 'tasks.json').exists()

    second = _say(client, "haan")
    assert second['handled'] is True
    queued = json.loads((tmp_path / 'tasks.json').read_text())
    assert queued[-1]['instruction'] == "login page theek karo"
    assert queued[-1]['state'] == 'queued'


def test_an_approval_is_queued_on_the_same_queue_as_telegram(client, tmp_path):
    assert _say(client, "approve 245")['needs_confirmation'] is True
    assert not (tmp_path / 'cmds.json').exists()

    done = _say(client, "haan")
    assert done['kind'] == vc.APPROVE
    commands = json.loads((tmp_path / 'cmds.json').read_text())
    assert commands[-1]['text'] == "/approve 245"


def test_a_bare_number_completes_an_approval(client, tmp_path):
    assert "PR number" in _say(client, "approve")['reply']
    readback = _say(client, "245")
    assert "245" in readback['reply'] and readback['needs_confirmation'] is True
    _say(client, "haan")
    assert json.loads((tmp_path / 'cmds.json').read_text())[-1]['text'] == "/approve 245"


def test_saying_no_cancels_instead_of_acting(client, tmp_path):
    _say(client, "approve 245")
    cancelled = _say(client, "nahi")
    assert cancelled['kind'] == 'cancelled'
    assert not (tmp_path / 'cmds.json').exists()


def test_an_unrelated_sentence_drops_the_pending_action(client, tmp_path):
    _say(client, "approve 245")
    # A new thought must not confirm the old one.
    assert _say(client, "aaj mausam kaisa hai")['handled'] is False
    assert not (tmp_path / 'cmds.json').exists()


def test_a_non_owner_is_refused_and_nothing_is_queued(client, tmp_path):
    with client.session_transaction() as sess:
        sess['user_id'] = 99
        sess['role'] = 'user'
    refused = _say(client, "approve 245")
    assert refused['handled'] is True
    assert refused['reply'] == vc.NOT_OWNER_TEXT
    assert _say(client, "haan")['handled'] is False
    assert not (tmp_path / 'cmds.json').exists()


def test_a_plain_question_still_reaches_the_model(client):
    assert _say(client, "tum kaise ho")['handled'] is False


# ---------------------------------------------------------------- the prompt
def test_the_owner_is_named_in_the_spoken_prompt():
    owner_prompt = voice.system_prompt("Aakash")
    assert "Aakash" in owner_prompt
    assert "owner and creator" in owner_prompt
    assert "owner and creator" not in voice.system_prompt(None)


def test_the_prompt_offers_singing_instead_of_denying_it():
    """It was told "you cannot sing" after it could - so it refused its own feature."""
    prompt = voice.system_prompt("Aakash").lower()
    assert "cannot sing" not in prompt
    assert "no melody" not in prompt
    assert "you can sing" in prompt
    assert "gaana sunao" in prompt
    assert "never a flat refusal" in prompt


def test_the_chat_prompt_names_the_owner_only_for_the_owner(monkeypatch):
    monkeypatch.setenv('GLUTEN_OWNER_IDS', '7')
    from genesis_protocol.ai.agent import GenesisAgent

    agent = GenesisAgent()
    assert "your owner and creator" in agent._get_system_prompt(7)
    assert "your owner and creator" not in agent._get_system_prompt(99)

def test_the_admin_account_counts_as_the_owner(client):
    # The admin is seeded from ADMIN_PASSWORD, so it is the person who runs the
    # deployment - the one the merge gate expects to approve.
    import web.app as webapp

    webapp._VOICE_PENDING.clear()
    with client.session_transaction() as sess:
        sess['user_id'] = 4242          # not in the owner ids
        sess['role'] = 'admin'
    assert "245" in _say(client, "approve 245")['reply']


def test_an_ordinary_user_is_still_not_the_owner(client):
    import web.app as webapp

    webapp._VOICE_PENDING.clear()
    with client.session_transaction() as sess:
        sess['user_id'] = 4242
        sess['role'] = 'user'
    assert _say(client, "approve 245")['reply'] == vc.NOT_OWNER_TEXT


def test_owner_state_is_readable_without_a_real_user_row():
    # "Does GLUTEN know it is me?" is decided from the session, so it can be
    # checked in a request context without exposing the owner ids.
    import web.app as webapp

    with webapp.app.test_request_context('/'):
        from flask import session as flask_session

        flask_session['user_id'] = 4242
        flask_session['role'] = 'admin'
        assert webapp._owner_name(4242) == 'Aakash'

        flask_session['role'] = 'user'
        assert webapp._owner_name(4242) is None

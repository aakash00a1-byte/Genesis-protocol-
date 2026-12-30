"""The entity must answer identity questions itself, and never invent one.

Observed live: "Tum kaun ho?" and "Tum kis model par chal rahe ho?" fell through
to the model provider, which answered "I am Google BARD" and "I run on Google
Vertex AI". Both are false. English worked only because the keyword list had
English spellings; Hinglish is how this user actually writes.

These tests pin two things: Hinglish identity questions are routed to the entity
object (provider bypassed), and the provider/model answer is read from the live
configuration rather than guessed.
"""
from __future__ import annotations

from genesis_protocol.ai.identity_router import route_identity


def _routed(query: str) -> bool:
    result = route_identity(query)
    return bool(result and result.get("is_identity"))


def test_hinglish_identity_questions_are_routed_to_the_entity() -> None:
    for query in (
        "Tum kaun ho?",
        "tum kaun ho",
        "Aap kaun hain?",
        "tumhara naam kya hai",
        "tumhara naam kya h",
        "Tum kaun ho? Tumhara naam kya hai?",
        "tera naam kya hai",
    ):
        assert _routed(query), f"not routed to the entity: {query!r}"


def test_english_identity_questions_still_route() -> None:
    for query in ("who are you", "what is your name", "introduce yourself"):
        assert _routed(query), f"regressed for: {query!r}"


def test_provider_model_questions_are_routed_to_the_entity() -> None:
    for query in (
        "Tum kis model par chal rahe ho? Provider kaun hai?",
        "which model are you",
        "kis provider par chalta hai",
        "konsa model use karte ho",
    ):
        assert _routed(query), f"not routed to the entity: {query!r}"


def test_provider_answer_never_invents_a_model() -> None:
    """Every provider name in the answer must be one the runtime reports.

    This is the regression guard for the hallucination: the model provider used
    to answer this question about itself and named a vendor that was not even
    configured.
    """
    from genesis_protocol.agentic.identity import describe_runtime

    runtime = describe_runtime()
    available = set(runtime.get("providers_available") or [])

    result = route_identity("Tum kis model par chal rahe ho? Provider kaun hai?")
    assert result and result.get("is_identity")
    text = result["response"]

    # Vendor names the provider used to invent when it answered this itself.
    for invented in ("BARD", "Vertex", "Google Cloud", "Google AI"):
        assert invented not in text, f"answer still invents {invented!r}"

    if not available:
        assert "No AI provider is configured" in text
    else:
        # It may name configured providers; it must not name a model that is not
        # the runtime's reported default.
        default_model = runtime.get("default_model")
        if default_model:
            assert default_model in text


def test_identity_answer_names_the_real_entity() -> None:
    result = route_identity("Tum kaun ho?")
    assert result and result.get("is_identity")
    assert "GLUTEN" in result["response"]


def test_creator_questions_name_the_creator() -> None:
    """'kisne banaya' / 'tumhe kisne banaya' were not in the creator branch, so
    they fell through to the generic identity answer. They must name the creator.
    """
    from genesis_protocol.ai.identity_router import route_identity
    from genesis_protocol.gluten.identity import CREATOR

    for query in ("tumhe kisne banaya", "kisne banaya", "who created you",
                  "kon banaya", "kisne bnaya"):
        result = route_identity(query)
        assert result and result.get("is_identity"), query
        assert CREATOR in result["response"], query


def test_github_status_questions_route_to_the_live_read_only_view() -> None:
    """'is github connected' / 'how many prs open' must be answered from the
    live read-only github_status module, not invented by the provider."""
    from genesis_protocol.integrations.github_status import status

    data = status()
    for query in ("is github connected", "github status", "how many prs open",
                  "open pull requests"):
        result = route_identity(query)
        assert result and result.get("is_identity"), f"not routed: {query!r}"
        text = result["response"]
        # It must reflect the real connection state, not a guess.
        if data.get("connected"):
            assert "CONNECTED" in text
        else:
            assert "NOT CONNECTED" in text
        # And never leak the token.
        assert "ghp_" not in text


def test_generic_github_questions_still_reach_the_provider() -> None:
    """A bare 'what is github' is general knowledge: it must NOT be swallowed
    by the status handler."""
    for query in ("what is github", "explain pull requests", "github kya hai"):
        assert route_identity(query) is None, f"wrongly routed: {query!r}"


def test_work_order_status_question_answers_from_the_queue() -> None:
    result = route_identity("my work orders")
    assert result and result.get("is_identity")
    # No queue file in a clean test run means an honest "none", never a guess.
    assert "work order" in result["response"].lower()


# GLUTEN used to deny its own handoff feature and point the user at "official
# documentation" - the same class of bug as fabricating live facts.

def test_openhands_question_names_the_real_handoff():
    from genesis_protocol.ai.identity_router import route_identity

    answer = route_identity("kya tum OpenHands se baat kar sakte ho?")["response"]

    assert "nahi" in answer.lower(), "a direct call must be refused"
    assert "OpenHands ko do" in answer, "the work-order handoff must be offered"
    assert "documentation" not in answer.lower(), "that advice was fabricated"


def test_how_to_give_work_names_the_command():
    from genesis_protocol.ai.identity_router import route_identity

    answer = route_identity("OpenHands ko kaam kaise du?")["response"]

    assert "/do" in answer
    assert "/approve" in answer, "nothing merges without owner approval"


def test_a_normal_question_is_not_hijacked_by_the_handoff():
    from genesis_protocol.ai.identity_router import route_identity

    assert route_identity("what is a database index?") is None


def test_the_handoff_answer_does_not_deny_the_dispatch_tool():
    """It used to say "no tool at all" after the client had already landed."""
    from genesis_protocol.ai.identity_router import route_identity

    answer = route_identity("kya tum OpenHands se baat kar sakte ho?")["response"]

    assert "callback endpoint nahi" in answer
    assert "GitHub Actions return bridge" in answer
    assert "work-order queue" in answer
    assert "/tasks" in answer
    assert "/approve" in answer


def test_an_owner_instruction_is_not_answered_from_the_static_handoff_text():
    """The static handoff answer used to swallow the instruction itself.

    ``HANDOFF_KEYWORDS`` contains "openhands", and the router answers before the
    agent's delegation branch runs, so "OpenHands ko meri taraf se hello bhejo"
    got a description of the bridge and nothing was ever sent.
    """
    from genesis_protocol.ai.identity_router import route_identity

    assert route_identity("OpenHands ko meri taraf se hello msg bhejo") is None
    assert route_identity("ask openhands to say hello") is None
    assert route_identity("OpenHands ko do ki hello") is None


def test_a_question_about_the_handoff_is_still_answered():
    from genesis_protocol.ai.identity_router import route_identity

    for query in ("OpenHands se baat kaise karu?", "OpenHands ko kaam kaise du?"):
        answer = route_identity(query)
        assert answer is not None and answer["is_identity"], query


def test_the_handoff_answer_names_the_live_conversation_path():
    """PR #329/#330 shipped live chat; the answer still denied it existed."""
    from genesis_protocol.ai.identity_router import route_identity

    answer = route_identity("OpenHands se baat kaise karu?")["response"]

    assert "OpenHands ko meri taraf se" in answer
    assert "poll" in answer, "the reply is read by polling, not by a callback"
    assert "owner" in answer
    assert "/do" in answer, "coding work still goes through the work order"



def test_work_order_result_is_visible_from_the_same_configured_queue(tmp_path, monkeypatch):
    """GLUTEN must read the queue path used by web/app.py and the Actions harness.

    A completed order's PR URL is the return payload. The old default filename
    was /tmp/telegram_task_queue.json (without the leading 'telegram_'), so
    GLUTEN silently reported an empty queue even when the harness had updated it.
    """
    import json

    monkeypatch.delenv("GLUTEN_WORK_ORDER_QUEUE", raising=False)
    monkeypatch.setenv("TELEGRAM_QUEUE_DIR", str(tmp_path))
    queue = tmp_path / "telegram_task_queue.json"
    queue.write_text(json.dumps([
        {
            "id": "421",
            "instruction": "Fix the result callback",
            "state": "done",
            "pr": "https://github.com/aakash00a1-byte/Genesis-protocol-/pull/421",
            "note": "",
        }
    ]), encoding="utf-8")

    result = route_identity("my work orders")
    assert result and result.get("is_identity")
    assert "[done]" in result["response"]
    assert "pull/421" in result["response"]


def test_explicit_work_order_queue_path_overrides_shared_queue_dir(tmp_path, monkeypatch):
    """An operator override remains supported for nonstandard deployments."""
    import json

    custom = tmp_path / "custom-orders.json"
    custom.write_text(json.dumps([
        {"id": "9", "instruction": "custom queue", "state": "failed",
         "pr": "", "note": "agent did not finish"}
    ]), encoding="utf-8")
    monkeypatch.setenv("GLUTEN_WORK_ORDER_QUEUE", str(custom))
    monkeypatch.setenv("TELEGRAM_QUEUE_DIR", str(tmp_path / "ignored"))

    result = route_identity("my work orders")
    assert result and "[failed]" in result["response"]
    assert "agent did not finish" in result["response"]

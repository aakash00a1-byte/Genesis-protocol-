"""Conversation intelligence: language, intent, turns and honest self-status.

The live failures these pin: every message reached the model as a first
message (so a follow-up had nothing to refer to), "hmm" was answered as a new
question, and a status question could be answered with invented activity.
"""
from __future__ import annotations

import asyncio
import sqlite3

import pytest

from genesis_protocol.ai.conversation import (
    TurnStore,
    ack_polarity,
    ack_reply,
    build_turns,
    classify_intent,
    detect_language,
    greeting_reply,
    language_directive,
    last_assistant_turn,
    load_db_turns,
    preferred_language,
    style_directive,
)
from genesis_protocol.ai.status_report import collect_state, render


class TestLanguage:
    def test_hinglish_is_detected(self):
        assert detect_language("kya haal hai bhai") == "hinglish"
        assert detect_language("casimir effect kya hai") == "hinglish"

    def test_english_is_detected(self):
        assert detect_language("What is the Casimir effect?") == "english"

    def test_hindi_script_is_detected(self):
        assert detect_language("कैसा है ये") == "hindi"

    def test_a_filler_carries_no_signal(self):
        # "hmm" and a bare number say nothing about language; guessing from
        # them would flip an English conversation into Hinglish.
        assert detect_language("hmm") is None
        assert detect_language("42") is None
        assert detect_language("") is None

    def test_filler_inherits_the_previous_language(self):
        history = [{"role": "user", "content": "What is entropy?"}]
        assert preferred_language("hmm", history) == "english"
        history = [{"role": "user", "content": "entropy kya hai"}]
        assert preferred_language("hmm", history) == "hinglish"

    def test_default_is_hinglish_without_any_signal(self):
        assert preferred_language("hmm", []) == "hinglish"

    def test_directive_names_the_language(self):
        assert "English" in language_directive("english")
        assert "Devanagari" in language_directive("hindi")
        assert "Hinglish" in language_directive("hinglish")


class TestIntent:
    @pytest.mark.parametrize("text", ["hi", "Hello", "namaste", "hey genesis", "good morning"])
    def test_greetings(self, text):
        assert classify_intent(text) == "greeting"

    def test_a_question_that_starts_with_a_greeting_is_not_a_greeting(self):
        assert classify_intent("hi, casimir effect kya hai") != "greeting"

    @pytest.mark.parametrize("text", ["hmm", "achha", "nahi", "ok", "theek hai", "haan yaar", "no"])
    def test_acknowledgements(self, text):
        assert classify_intent(text) == "ack"

    @pytest.mark.parametrize(
        "text",
        ["kya kar rahe ho", "what are you doing", "status", "tumhara status batao", "koi task chal raha hai"],
    )
    def test_status_questions(self, text):
        assert classify_intent(text) == "status"

    def test_a_research_question_is_not_status(self):
        assert classify_intent("what is the status of the casimir research paper") != "status"

    def test_short_question(self):
        assert classify_intent("casimir effect kya hai") == "short_question"

    def test_research(self):
        assert classify_intent(
            "derive the tensor perturbation bound for the lattice hamiltonian "
            "and compare it with the interferometer dataset"
        ) == "research"

    def test_empty(self):
        assert classify_intent("   ") == "empty"


class TestDeterministicReplies:
    def test_greeting_is_short_and_on_mission(self):
        reply = greeting_reply("hinglish")
        assert "GLUTEN" in reply
        assert "Genesis Protocol" in reply
        assert len(reply) < 300
        # The mission must not be replaced by a generic assistant blurb.
        assert "research" in reply.lower()

    def test_ack_never_asks_a_question_back(self):
        for text in ("hmm", "achha", "nahi", "theek hai"):
            reply = ack_reply(text, "hinglish", "Kuch aur?")
            assert "?" not in reply

    def test_negative_and_affirmative_differ(self):
        assert ack_reply("nahi", "hinglish") != ack_reply("haan", "hinglish")

    def test_polarity(self):
        assert ack_polarity("nahi") == "negative"
        assert ack_polarity("haan") == "affirmative"
        assert ack_polarity("hmm") == "neutral"

    def test_ack_is_language_aware(self):
        assert ack_reply("nahi", "english") == "Understood, dropping that."
        assert ack_reply("nahi", "hindi") == "ठीक है, छोड़ देते हैं।"

    def test_style_directive_is_shape_specific(self):
        assert "one or two sentences" in style_directive("short_question", "hinglish")
        assert "mechanism" in style_directive("research", "hinglish")


class TestTurns:
    def test_build_turns_keeps_order_and_roles(self):
        history = [
            {"role": "user", "content": "q1"},
            {"role": "assistant", "content": "a1"},
            {"role": "user", "content": "q2"},
        ]
        assert build_turns(history) == history

    def test_build_turns_drops_unknown_roles_and_empty_content(self):
        history = [
            {"role": "system", "content": "ignore me"},
            {"role": "user", "content": ""},
            {"role": "assistant", "content": "kept"},
        ]
        assert build_turns(history) == [{"role": "assistant", "content": "kept"}]

    def test_build_turns_truncates_long_content_and_caps_length(self):
        history = [{"role": "user", "content": "x" * 5000} for _ in range(20)]
        turns = build_turns(history, limit=4, max_chars=100)
        assert len(turns) == 4
        assert all(len(t["content"]) == 100 for t in turns)

    def test_last_assistant_turn(self):
        history = [
            {"role": "assistant", "content": "first"},
            {"role": "user", "content": "q"},
            {"role": "assistant", "content": "second"},
        ]
        assert last_assistant_turn(history) == "second"

    def test_turn_store_is_bounded_and_durable(self, tmp_path):
        path = str(tmp_path / "turns.json")
        store = TurnStore(path=path, max_turns=4)
        for i in range(10):
            store.append("tg:1", "user", f"m{i}")
        assert len(store.recent("tg:1")) == 4
        reopened = TurnStore(path=path, max_turns=4)
        assert [t["content"] for t in reopened.recent("tg:1")] == ["m6", "m7", "m8", "m9"]

    def test_turn_store_isolates_keys(self, tmp_path):
        store = TurnStore(path=str(tmp_path / "turns.json"))
        store.append("tg:1", "user", "secret one")
        store.append("tg:2", "user", "secret two")
        assert store.recent("tg:1")[0]["content"] == "secret one"
        assert store.recent("tg:2")[0]["content"] == "secret two"
        store.clear("tg:1")
        assert store.recent("tg:1") == []


class TestDbTurnsPrivacy:
    def _db(self):
        conn = sqlite3.connect(":memory:")
        conn.execute(
            "CREATE TABLE chat_history (id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "user_id INTEGER, message TEXT, response TEXT)"
        )
        conn.executemany(
            "INSERT INTO chat_history (user_id, message, response) VALUES (?, ?, ?)",
            [
                (1, "user one question", "user one answer"),
                (2, "user two secret", "user two answer"),
                (1, "user one follow-up", "user one second answer"),
            ],
        )
        conn.commit()
        return conn

    def test_returns_oldest_first_pairs(self):
        turns = load_db_turns(self._db(), 1, limit=5)
        assert [t["role"] for t in turns] == ["user", "assistant", "user", "assistant"]
        assert turns[0]["content"] == "user one question"
        assert turns[-1]["content"] == "user one second answer"

    def test_never_returns_another_users_turns(self):
        turns = load_db_turns(self._db(), 1, limit=50)
        joined = " ".join(t["content"] for t in turns)
        assert "user two secret" not in joined

    def test_missing_table_is_not_a_crash(self):
        conn = sqlite3.connect(":memory:")
        assert load_db_turns(conn, 1) == []


class TestHonestStatus:
    def test_idle_when_no_task_exists(self, tmp_path, monkeypatch):
        monkeypatch.setenv("GLUTEN_TASK_DB", str(tmp_path / "tasks.json"))
        monkeypatch.setenv("GLUTEN_WORK_ORDER_QUEUE", str(tmp_path / "orders.json"))
        state = collect_state(1)
        assert state["state"] == "idle"
        text = render(state, "hinglish")
        assert "IDLE" in text
        # An idle report must not describe work that is not happening.
        assert "research cycle" in text

    def test_active_when_a_task_is_running(self, tmp_path, monkeypatch):
        monkeypatch.setenv("GLUTEN_TASK_DB", str(tmp_path / "tasks.json"))
        monkeypatch.setenv("GLUTEN_WORK_ORDER_QUEUE", str(tmp_path / "orders.json"))
        from genesis_protocol.agentic.tasks import TaskStore

        store = TaskStore(path=str(tmp_path / "tasks.json"))
        task = store.create(user_id=1, goal="verify casimir bound")
        store.set_state(1, task.id, "running")

        state = collect_state(1)
        assert state["state"] == "active"
        text = render(state, "english")
        assert "verify casimir bound" in text

    def test_unreadable_store_is_unknown_not_idle(self, tmp_path, monkeypatch):
        monkeypatch.setenv("GLUTEN_TASK_DB", str(tmp_path / "tasks.json"))
        monkeypatch.setenv("GLUTEN_WORK_ORDER_QUEUE", str(tmp_path / "orders.json"))
        import genesis_protocol.ai.status_report as status_report

        def boom(user_id):
            raise OSError("disk unreadable")

        monkeypatch.setattr(status_report, "_read_tasks", boom)
        state = collect_state(1)
        assert state["state"] == "unknown"
        text = render(state, "hinglish")
        assert "padha nahi ja saka" in text

    def test_failed_task_is_reported_as_a_blocker(self, tmp_path, monkeypatch):
        monkeypatch.setenv("GLUTEN_TASK_DB", str(tmp_path / "tasks.json"))
        monkeypatch.setenv("GLUTEN_WORK_ORDER_QUEUE", str(tmp_path / "orders.json"))
        from genesis_protocol.agentic.tasks import TaskStore

        store = TaskStore(path=str(tmp_path / "tasks.json"))
        task = store.create(user_id=1, goal="run simulation")
        store.set_state(1, task.id, "failed", error="timeout")

        state = collect_state(1)
        assert state["blockers"]
        assert "run simulation" in render(state, "english")


class TestAgentWiring:
    def _agent(self, monkeypatch, tmp_path):
        monkeypatch.setenv("GLUTEN_TASK_DB", str(tmp_path / "tasks.json"))
        monkeypatch.setenv("GLUTEN_WORK_ORDER_QUEUE", str(tmp_path / "orders.json"))
        monkeypatch.setenv("GLUTEN_OWNER_IDS", "1")
        from genesis_protocol.ai.agent import GenesisAgent

        return GenesisAgent()

    def test_greeting_does_not_call_a_provider(self, monkeypatch, tmp_path):
        agent = self._agent(monkeypatch, tmp_path)
        called = {"n": 0}

        async def boom(*args, **kwargs):
            called["n"] += 1
            raise AssertionError("provider must not be called for a greeting")

        monkeypatch.setattr(agent.provider_chain, "call", boom)
        result = asyncio.run(agent.process("hi", user_id=2))
        assert result.provider_used == "greeting_rule"
        assert "GLUTEN" in result.response
        assert called["n"] == 0

    def test_ack_uses_the_previous_turn_and_asks_nothing_back(self, monkeypatch, tmp_path):
        agent = self._agent(monkeypatch, tmp_path)
        history = [
            {"role": "user", "content": "casimir effect kya hai"},
            {"role": "assistant", "content": "Casimir effect vacuum fluctuations se aata hai."},
        ]
        result = asyncio.run(agent.process("nahi", user_id=2, history=history))
        assert result.provider_used == "ack_rule"
        assert "?" not in result.response

    def test_status_is_read_from_the_task_store(self, monkeypatch, tmp_path):
        agent = self._agent(monkeypatch, tmp_path)
        result = asyncio.run(agent.process("kya kar rahe ho", user_id=2))
        assert result.provider_used == "status_report"
        assert "IDLE" in result.response

    def test_history_and_directives_reach_the_provider(self, monkeypatch, tmp_path):
        agent = self._agent(monkeypatch, tmp_path)
        captured = {}

        class FakeResponse:
            def __init__(self, content):
                self.content = content

        class FakeResult:
            success = True
            response = None
            provider_used = "fake"
            model_used = "fake"
            error = None
            attempts = 1

        async def fake_call(messages, user_input=None, bypass_scoring=False,
                            preferred_provider=None):
            captured["messages"] = messages
            captured["preferred_provider"] = preferred_provider
            result = FakeResult()
            result.response = FakeResponse("Casimir effect vacuum se aata hai.")
            return result

        monkeypatch.setattr(agent.provider_chain, "call", fake_call)
        monkeypatch.setattr(agent, "_get_system_prompt", lambda user_id=0: "SYSTEM")

        history = [
            {"role": "user", "content": "vacuum energy kya hai"},
            {"role": "assistant", "content": "Vacuum energy zero-point energy hai."},
        ]
        asyncio.run(agent.process("aur casimir effect?", user_id=2, history=history))

        messages = captured["messages"]
        roles = [m["role"] for m in messages]
        contents = " ".join(m["content"] for m in messages)
        assert roles[0] == "system"
        # History is present, in order, before the new user message.
        assert {"role": "user", "content": "vacuum energy kya hai"} in messages
        assert {"role": "assistant", "content": "Vacuum energy zero-point energy hai."} in messages
        assert messages[-1] == {"role": "user", "content": "aur casimir effect?"}
        assert "LANGUAGE:" in contents
        assert "Hinglish" in contents
        assert "SHAPE:" in contents

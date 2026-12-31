"""Webhook routing for the multi-LLM council (/council).

The Space webhook runs a deliberation and queues the reconciled answer. These
tests drive the real Flask route, with the reply queue redirected to a temp dir
and the council fed in-process providers, so the routing and the answer
formatting are exercised for real.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from genesis_protocol.ai.council import LLMCouncil  # noqa: E402
from genesis_protocol.ai.providers.base_provider import AIResponse  # noqa: E402


class FakeProvider:
    def __init__(self, name, answer):
        self.name = name
        self.answer = answer

    def is_configured(self):
        return True

    def should_use(self):
        return True

    def get_default_model(self):
        return f"{self.name}-model"

    async def generate(self, request):
        return AIResponse(content=self.answer, provider=self.name,
                          model=f"{self.name}-model", tokens_used=5, latency_ms=3)


class FakeScoring:
    def analyze_intent(self, query):
        return None

    def score_models(self, query, intent, available):
        from genesis_protocol.ai.scoring_engine import ModelScore
        return [ModelScore(provider=p, model_name=f"{p}-model", score=1.0)
                for p in available]


class FakeChain:
    def __init__(self, providers):
        self._providers = providers
        self._scoring = FakeScoring()

    def get_available_providers(self):
        return list(self._providers)

    def _map_model_to_provider(self, model, provider, provider_obj):
        return model


@pytest.fixture
def client(tmp_path, monkeypatch):
    import web.app as appmod

    monkeypatch.setattr(appmod, "TELEGRAM_TASK_QUEUE", str(tmp_path / "tasks.json"))
    monkeypatch.setattr(appmod, "TELEGRAM_REPLY_QUEUE", str(tmp_path / "replies.json"))
    monkeypatch.setattr(appmod, "TELEGRAM_COMMAND_QUEUE", str(tmp_path / "commands.json"))
    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", "test-webhook-secret")

    providers = {
        "alpha": FakeProvider("alpha", "The answer is 42."),
        "beta": FakeProvider("beta", "The answer is 42."),
        "gamma": FakeProvider("gamma", "Something unrelated."),
    }
    # The handler imports get_council at call time, so patching the module
    # attribute is enough to inject the fake chain.
    from genesis_protocol.ai import council as council_mod
    monkeypatch.setattr(council_mod, "get_council", lambda: LLMCouncil(chain=FakeChain(providers)))

    appmod.app.config["TESTING"] = True
    c = appmod.app.test_client()
    # The webhook fails closed without the shared secret.
    c.environ_base = {"HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN": "test-webhook-secret"}
    return c, tmp_path


def _msg(text, chat_id=1863492058):
    return {"message": {"text": text, "from": {"id": chat_id}, "chat": {"id": chat_id}}}


def _replies(tmp_path):
    import json
    path = tmp_path / "replies.json"
    return json.loads(path.read_text()) if path.exists() else []


def test_council_without_question_shows_help(client):
    c, tmp_path = client
    resp = c.post("/api/telegram/webhook", json=_msg("/council"))
    assert resp.status_code == 200
    assert resp.get_json()["queued"] == "council-help"
    assert any("Council" in r["text"] for r in _replies(tmp_path))


def test_council_answers_and_reports_members(client):
    c, tmp_path = client
    resp = c.post("/api/telegram/webhook", json=_msg("/council what is the answer?"))
    assert resp.status_code == 200
    assert resp.get_json()["queued"] == "council"
    replies = _replies(tmp_path)
    assert replies
    assert "Council" in replies[-1]["text"]
    assert "42" in replies[-1]["text"]


def test_council_vote_strategy_parsed(client):
    c, tmp_path = client
    resp = c.post("/api/telegram/webhook", json=_msg("/council vote what is the answer?"))
    assert resp.status_code == 200
    text = _replies(tmp_path)[-1]["text"]
    assert "vote" in text.lower()
    assert "42" in text


class FailingProvider(FakeProvider):
    """A member that is down: the council records the failure, it does not raise."""

    async def generate(self, request):
        raise RuntimeError(f"{self.name} down")


def _patch_council(monkeypatch, providers):
    from genesis_protocol.ai import council as council_mod
    monkeypatch.setattr(council_mod, "get_council",
                        lambda: LLMCouncil(chain=FakeChain(providers)))


@pytest.mark.parametrize("command", ["vote", "synth"])
def test_council_strategies_survive_a_failing_member(client, monkeypatch, command):
    """VOTE and SYNTHESIS answer from the survivors and report the one that was down."""
    c, tmp_path = client
    _patch_council(monkeypatch, {
        "alpha": FailingProvider("alpha", ""),
        "beta": FakeProvider("beta", "The answer is 42."),
        "gamma": FakeProvider("gamma", "The answer is 42."),
    })
    resp = c.post("/api/telegram/webhook", json=_msg(f"/council {command} what is the answer?"))
    assert resp.status_code == 200
    assert resp.get_json()["queued"] == "council"
    text = _replies(tmp_path)[-1]["text"]
    assert command in text.lower()
    assert "42" in text
    # A member that was down is reported, not silently dropped from the summary.
    assert "alpha✗" in text
    assert "beta✓" in text
    if command == "synth":
        # Two survivors were merged, so synthesis really happened.
        assert "| merged" in text



class MergeFailsProvider(FakeProvider):
    """Answers once, then fails the synthesis call that would merge the others."""

    def __init__(self, name, answer):
        super().__init__(name, answer)
        self.calls = 0

    async def generate(self, request):
        self.calls += 1
        if self.calls > 1:
            raise RuntimeError(f"{self.name} merge failed")
        return await super().generate(request)


def test_synthesis_that_could_not_merge_does_not_claim_a_merged_answer(client, monkeypatch):
    """A fallback to the chair's own answer must be named in the reply."""
    c, tmp_path = client
    _patch_council(monkeypatch, {
        "beta": MergeFailsProvider("beta", "The chair answer is 42."),
        "gamma": FakeProvider("gamma", "The answer is 42."),
    })
    resp = c.post("/api/telegram/webhook", json=_msg("/council synth what is the answer?"))
    assert resp.status_code == 200
    text = _replies(tmp_path)[-1]["text"]
    assert "42" in text
    assert "merge failed" in text.lower()
    assert "| merged" not in text

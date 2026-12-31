"""Tests for the multi-LLM council.

The council's job is orchestration: ask several models, then reconcile. These
tests drive it with small in-process providers that return fixed text, so the
reconciliation logic (voting, best-pick, synthesis, consensus) is exercised on
real code paths instead of being mocked out.
"""
from __future__ import annotations

import asyncio

import pytest

from genesis_protocol.ai.council import (
    CouncilMember,
    CouncilStrategy,
    LLMCouncil,
    answer_similarity,
)
from genesis_protocol.ai.providers.base_provider import AIResponse


class FakeProvider:
    """A provider that returns a canned answer and never touches the network."""

    def __init__(self, name: str, answer: str, fail: bool = False):
        self.name = name
        self.answer = answer
        self.fail = fail
        self.calls = 0

    def is_configured(self) -> bool:
        return True

    def should_use(self) -> bool:
        return True

    def get_default_model(self) -> str:
        return f"{self.name}-model"

    async def generate(self, request) -> AIResponse:
        self.calls += 1
        if self.fail:
            raise RuntimeError(f"{self.name} down")
        return AIResponse(content=self.answer, provider=self.name,
                          model=f"{self.name}-model", tokens_used=10, latency_ms=5)


class BrokenPreflightProvider(FakeProvider):
    """A provider whose pre-flight checks raise instead of answering."""

    def is_configured(self) -> bool:
        raise RuntimeError(f"{self.name} config unreadable")


class ChairFailsOnMerge(FakeProvider):
    """Answers once, then fails the second (synthesis) call."""

    async def generate(self, request) -> AIResponse:
        if self.calls:
            raise RuntimeError(f"{self.name} merge failed")
        return await super().generate(request)


class CircuitOpenProvider(FakeProvider):
    """A provider the circuit breaker has taken out of service."""

    def should_use(self) -> bool:
        return False


class FakeScoring:
    """Minimal scoring stand-in that ranks providers in a fixed order."""

    def __init__(self, order):
        self._order = order

    def analyze_intent(self, query):
        return None

    def score_models(self, query, intent, available):
        from genesis_protocol.ai.scoring_engine import ModelScore
        return [ModelScore(provider=p, model_name=f"{p}-model", score=1.0 - i * 0.1)
                for i, p in enumerate(self._order) if p in available]


class FakeChain:
    """A provider chain stub exposing only what the council uses."""

    def __init__(self, providers, order=None):
        self._providers = providers
        self._scoring = FakeScoring(order or list(providers))

    def get_available_providers(self):
        return list(self._providers)

    def _map_model_to_provider(self, model, provider, provider_obj):
        return model


def _council(providers, order=None):
    return LLMCouncil(chain=FakeChain(providers, order))


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def test_similarity_bounds():
    assert answer_similarity("same words here", "same words here") == 1.0
    assert answer_similarity("alpha beta", "gamma delta") == 0.0
    assert 0.0 < answer_similarity("the cat sat", "the cat ran") < 1.0


def test_best_strategy_returns_a_member_answer():
    providers = {
        "a": FakeProvider("a", "answer from a"),
        "b": FakeProvider("b", "answer from b"),
    }
    result = run(_council(providers).deliberate(
        [{"role": "user", "content": "hi"}], strategy=CouncilStrategy.BEST, size=2))
    assert result.success
    assert result.answer in {"answer from a", "answer from b"}
    assert result.winner is not None
    assert len(result.members) == 2


def test_a_failing_member_does_not_fail_the_council():
    providers = {
        "a": FakeProvider("a", "good answer", fail=True),
        "b": FakeProvider("b", "the surviving answer"),
    }
    result = run(_council(providers).deliberate(
        [{"role": "user", "content": "hi"}], strategy=CouncilStrategy.BEST, size=2))
    assert result.success
    assert result.answer == "the surviving answer"
    assert result.winner.provider == "b"


def test_all_members_failing_is_reported():
    providers = {
        "a": FakeProvider("a", "", fail=True),
        "b": FakeProvider("b", "", fail=True),
    }
    result = run(_council(providers).deliberate(
        [{"role": "user", "content": "hi"}], strategy=CouncilStrategy.BEST, size=2))
    assert not result.success
    assert "failed" in result.error.lower()


def test_vote_picks_the_majority_answer():
    providers = {
        "a": FakeProvider("a", "the capital of France is Paris"),
        "b": FakeProvider("b", "the capital of France is Paris"),
        "c": FakeProvider("c", "I like turtles"),
    }
    result = run(_council(providers).deliberate(
        [{"role": "user", "content": "capital of France?"}], strategy=CouncilStrategy.VOTE, size=3))
    assert result.success
    assert "Paris" in result.answer
    assert result.consensus >= 0.5


def test_vote_ignores_a_failing_member():
    providers = {
        "a": FakeProvider("a", "", fail=True),
        "b": FakeProvider("b", "the capital of France is Paris"),
        "c": FakeProvider("c", "the capital of France is Paris"),
    }
    result = run(_council(providers).deliberate(
        [{"role": "user", "content": "capital of France?"}], strategy=CouncilStrategy.VOTE, size=3))
    assert result.success
    assert "Paris" in result.answer
    assert len(result.members) == 3
    assert not [m for m in result.members if m.provider == "a"][0].ok
    # A failed member did not agree, so it lowers consensus: 2 of 3, not 100%.
    assert result.consensus == pytest.approx(2 / 3)


def test_vote_with_a_single_survivor_does_not_claim_unanimity():
    """Two failed members leave one answer; that is not 100% agreement."""
    providers = {
        "a": FakeProvider("a", "", fail=True),
        "b": FakeProvider("b", "", fail=True),
        "c": FakeProvider("c", "the capital of France is Paris"),
    }
    result = run(_council(providers).deliberate(
        [{"role": "user", "content": "capital of France?"}], strategy=CouncilStrategy.VOTE, size=3))
    assert result.success
    assert result.answer == "the capital of France is Paris"
    assert result.consensus == pytest.approx(1 / 3)


def test_synthesis_survives_a_failing_member():
    providers = {
        "a": FakeProvider("a", "", fail=True),
        "b": FakeProvider("b", "answer from b"),
        "c": FakeProvider("c", "answer from c"),
    }
    result = run(_council(providers).deliberate(
        [{"role": "user", "content": "hi"}], strategy=CouncilStrategy.SYNTHESIS, size=3))
    assert result.success
    assert result.answer in {"answer from b", "answer from c"}
    assert len(result.members) == 3
    assert not [m for m in result.members if m.provider == "a"][0].ok
    # Two survivors were merged, so the merge did happen despite the failure.
    assert result.merged is True


def test_synthesis_with_a_single_survivor_falls_back_to_that_member():
    providers = {
        "a": FakeProvider("a", "", fail=True),
        "b": FakeProvider("b", "the only answer"),
    }
    result = run(_council(providers).deliberate(
        [{"role": "user", "content": "hi"}], strategy=CouncilStrategy.SYNTHESIS, size=2))
    assert result.success
    assert result.answer == "the only answer"
    assert result.winner.provider == "b"
    # There was nobody to merge with, so this is not a merged answer.
    assert result.merged is False


def test_vote_ignores_a_member_that_returns_nothing():
    """A provider that answers with no content has failed, not voted."""
    providers = {
        "a": FakeProvider("a", ""),
        "b": FakeProvider("b", "the capital of France is Paris"),
        "c": FakeProvider("c", "the capital of France is Paris"),
    }
    result = run(_council(providers).deliberate(
        [{"role": "user", "content": "capital of France?"}], strategy=CouncilStrategy.VOTE, size=3))
    assert result.success
    assert "Paris" in result.answer
    silent = [m for m in result.members if m.provider == "a"][0]
    assert not silent.ok
    assert silent.error == "empty response"
    # The silent member did not agree, so consensus is 2 of 3, not 100%.
    assert result.consensus == pytest.approx(2 / 3)


def test_synthesis_ignores_a_member_that_returns_nothing():
    providers = {
        "a": FakeProvider("a", ""),
        "b": FakeProvider("b", "answer from b"),
        "c": FakeProvider("c", "answer from c"),
    }
    result = run(_council(providers).deliberate(
        [{"role": "user", "content": "hi"}], strategy=CouncilStrategy.SYNTHESIS, size=3))
    assert result.success
    assert result.answer in {"answer from b", "answer from c"}
    assert result.winner.provider != "a"


def test_all_members_returning_nothing_names_the_reason():
    providers = {"a": FakeProvider("a", ""), "b": FakeProvider("b", "   ")}
    result = run(_council(providers).deliberate(
        [{"role": "user", "content": "hi"}], strategy=CouncilStrategy.BEST, size=2))
    assert not result.success
    assert "empty response" in result.error
    assert "None" not in result.error


class RecordingProvider(FakeProvider):
    """Remembers every message list it was asked, to prove the question arrived."""

    def __init__(self, name, answer, fail=False):
        super().__init__(name, answer, fail)
        self.seen = []

    async def generate(self, request):
        self.seen.append([dict(m) for m in request.messages])
        return await super().generate(request)


def _question_only_council(strategy, question="capital of France?"):
    providers = {
        "a": FakeProvider("a", "", fail=True),
        "b": RecordingProvider("b", "the capital of France is Paris"),
        "c": RecordingProvider("c", "the capital of France is Paris"),
    }
    result = run(_council(providers).deliberate(
        [], user_input=question, strategy=strategy, size=3))
    return result, providers


def test_vote_with_only_user_input_and_a_failing_member_still_asks_the_question():
    """``user_input`` alone must reach the members; a failed one must not matter."""
    result, providers = _question_only_council(CouncilStrategy.VOTE)
    assert result.success
    assert "Paris" in result.answer
    assert not [m for m in result.members if m.provider == "a"][0].ok
    asked = providers["b"].seen
    assert asked and asked[0][-1]["content"] == "capital of France?"


def test_synthesis_with_only_user_input_and_a_failing_member_keeps_the_question():
    result, providers = _question_only_council(CouncilStrategy.SYNTHESIS)
    assert result.success
    assert result.answer
    assert not [m for m in result.members if m.provider == "a"][0].ok
    for provider in ("b", "c"):
        first = providers[provider].seen[0]
        assert first[-1]["content"] == "capital of France?"
    # The chair's second call is the merge; it must carry the question too.
    chair = [p for p in ("b", "c") if len(providers[p].seen) == 2]
    assert chair, "the strongest member should have been asked to merge"
    assert "capital of France?" in providers[chair[0]].seen[-1][-1]["content"]


def test_consensus_is_low_when_models_disagree():
    providers = {
        "a": FakeProvider("a", "one two three four five"),
        "b": FakeProvider("b", "six seven eight nine ten"),
    }
    result = run(_council(providers).deliberate(
        [{"role": "user", "content": "hi"}], strategy=CouncilStrategy.VOTE, size=2))
    assert result.success
    assert result.consensus <= 0.5


def test_no_providers_reports_cleanly():
    result = run(_council({}).deliberate([{"role": "user", "content": "hi"}]))
    assert not result.success
    assert "providers" in result.error.lower()


def test_candidates_are_one_per_provider():
    providers = {
        "a": FakeProvider("a", "x"),
        "b": FakeProvider("b", "y"),
        "c": FakeProvider("c", "z"),
    }
    council = _council(providers, order=["a", "b", "c"])
    picked = council._pick_candidates("hi", ["a", "b", "c"], size=2)
    assert len(picked) == 2
    assert len({p for p, _ in picked}) == 2


def test_member_ok_flag():
    assert CouncilMember(provider="a", model="m", content="hi").ok
    assert not CouncilMember(provider="a", model="m", content="", error="boom").ok


def test_vote_survives_a_member_whose_preflight_raises():
    """An unreadable config is a failed member, not a failed council."""
    providers = {
        "a": BrokenPreflightProvider("a", "unused"),
        "b": FakeProvider("b", "the capital of France is Paris"),
        "c": FakeProvider("c", "the capital of France is Paris"),
    }
    result = run(_council(providers).deliberate(
        [{"role": "user", "content": "capital of France?"}], strategy=CouncilStrategy.VOTE, size=3))
    assert result.success
    assert "Paris" in result.answer
    assert not [m for m in result.members if m.provider == "a"][0].ok
    assert result.consensus == pytest.approx(2 / 3)


def test_vote_ignores_a_circuit_open_member():
    providers = {
        "a": CircuitOpenProvider("a", "should never be used"),
        "b": FakeProvider("b", "the capital of France is Paris"),
        "c": FakeProvider("c", "the capital of France is Paris"),
    }
    result = run(_council(providers).deliberate(
        [{"role": "user", "content": "capital of France?"}], strategy=CouncilStrategy.VOTE, size=3))
    assert result.success
    assert "Paris" in result.answer
    failed = [m for m in result.members if m.provider == "a"][0]
    assert not failed.ok
    assert failed.error == "circuit open"


def test_synthesis_survives_a_circuit_open_member():
    providers = {
        "a": CircuitOpenProvider("a", "should never be used"),
        "b": FakeProvider("b", "answer from b"),
        "c": FakeProvider("c", "answer from c"),
    }
    result = run(_council(providers).deliberate(
        [{"role": "user", "content": "hi"}], strategy=CouncilStrategy.SYNTHESIS, size=3))
    assert result.success
    assert result.answer in {"answer from b", "answer from c"}
    assert result.winner.provider != "a"


def test_synthesis_falls_back_to_the_chair_when_the_merge_call_fails():
    """The chair answering once then failing the merge still yields an answer."""
    providers = {
        "a": ChairFailsOnMerge("a", "the chair answer"),
        "b": FakeProvider("b", "answer from b"),
    }
    result = run(_council(providers).deliberate(
        [{"role": "user", "content": "hi"}], strategy=CouncilStrategy.SYNTHESIS, size=2))
    assert result.success
    assert result.answer == "the chair answer"
    assert result.winner.provider == "a"
    # The chair's own answer is not a merge, and the result says so.
    assert result.merged is False


def test_vote_counts_a_failed_member_as_non_agreement():
    """A down member is not a vote for the winner; 2 of 3 is not unanimity."""
    providers = {
        "a": FakeProvider("a", "", fail=True),
        "b": FakeProvider("b", "the capital of France is Paris"),
        "c": FakeProvider("c", "the capital of France is Paris"),
    }
    result = run(_council(providers).deliberate(
        [{"role": "user", "content": "capital of France?"}], strategy=CouncilStrategy.VOTE, size=3))
    assert result.success
    assert result.consensus == pytest.approx(2 / 3)
    # The failure is still reported, so the answer is not presented as a
    # unanimous council verdict.
    failed = [m for m in result.members if m.provider == "a"][0]
    assert not failed.ok and "down" in failed.error


def test_synthesis_with_a_failed_member_keeps_the_failure_and_claims_no_consensus():
    providers = {
        "a": FakeProvider("a", "", fail=True),
        "b": FakeProvider("b", "answer from b"),
        "c": FakeProvider("c", "answer from c"),
    }
    result = run(_council(providers).deliberate(
        [{"role": "user", "content": "hi"}], strategy=CouncilStrategy.SYNTHESIS, size=3))
    assert result.success
    assert result.consensus == 0.0
    failed = [m for m in result.members if m.provider == "a"][0]
    assert not failed.ok and "down" in failed.error
    assert result.independence["is_evidence"] is False


def test_vote_with_two_failed_members_does_not_claim_agreement():
    """One survivor is not a consensus, whatever the reconciliation strategy."""
    providers = {
        "a": FakeProvider("a", "", fail=True),
        "b": FakeProvider("b", "", fail=True),
        "c": FakeProvider("c", "the capital of France is Paris"),
    }
    result = run(_council(providers).deliberate(
        [{"role": "user", "content": "capital of France?"}], strategy=CouncilStrategy.VOTE, size=3))
    assert result.success
    assert result.independence["agreement"] == 0.0
    assert result.independence["correlated_risk"] == "unknown"
    assert "genuine signal" not in " ".join(result.independence["reasons"])


def test_synthesis_with_two_failed_members_does_not_claim_agreement():
    providers = {
        "a": FakeProvider("a", "", fail=True),
        "b": FakeProvider("b", "", fail=True),
        "c": FakeProvider("c", "the only answer"),
    }
    result = run(_council(providers).deliberate(
        [{"role": "user", "content": "hi"}], strategy=CouncilStrategy.SYNTHESIS, size=3))
    assert result.success
    assert result.answer == "the only answer"
    assert result.independence["agreement"] == 0.0
    assert result.independence["correlated_risk"] == "unknown"

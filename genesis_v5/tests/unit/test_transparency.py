"""Tests for the transparency layer: no hidden failures, visible benefits."""
from __future__ import annotations

import json

import pytest
from genesis.bootstrap import build
from genesis.config.settings import Env, GenesisConfig
from genesis.kernel.kernel import KernelRequest
from genesis.transparency.ledger import (
    DecisionLedger,
    FailureLedger,
    TransparencyReport,
)


def test_decision_records_rationale_and_expected_benefit() -> None:
    ledger = DecisionLedger()
    decision = ledger.record(
        actor="tester",
        question="Which path?",
        chosen="coordinator",
        rationale="coordinator available",
        expected_benefit="verified multi-agent result",
        options=["coordinator", "direct"],
    )
    assert decision.rationale == "coordinator available"
    assert decision.expected_benefit == "verified multi-agent result"
    assert decision.outcome == "pending"


def test_resolve_closes_the_benefit_loop() -> None:
    ledger = DecisionLedger()
    decision = ledger.record(
        actor="tester",
        question="Which path?",
        chosen="direct",
        rationale="no coordinator",
        expected_benefit="a result",
    )
    ledger.resolve(
        decision.decision_id, outcome="success", actual_benefit="result produced"
    )
    report = ledger.benefit_report()
    assert report[0]["outcome"] == "success"
    assert report[0]["benefit_delivered"] is True
    assert ledger.unresolved() == []


def test_failure_guard_records_and_reraises() -> None:
    ledger = FailureLedger()
    with pytest.raises(ValueError):
        with ledger.guard(component="x", what="boom", impact="none"):
            raise ValueError("boom")
    assert ledger.count() == 1
    assert ledger.failures()[0].surfaced is True
    assert "ValueError" in ledger.failures()[0].why


def test_failure_capture_records_and_continues() -> None:
    ledger = FailureLedger()
    with ledger.capture(component="x", what="degraded", impact="reduced context"):
        raise RuntimeError("soft failure")
    assert ledger.count() == 1
    assert ledger.failures()[0].impact == "reduced context"


def test_kernel_run_records_a_resolved_decision() -> None:
    cfg = GenesisConfig(env=Env.TESTING, offline=True)
    kernel = build(cfg)
    response = kernel.run(KernelRequest(task="summarize the build status", actor="u"))
    assert response.ok

    decisions = kernel.transparency.decisions.decisions()
    assert len(decisions) == 1
    assert decisions[0].outcome == "success"
    assert decisions[0].expected_benefit
    assert decisions[0].actual_benefit
    assert kernel.transparency.decisions.unresolved() == []


def test_snapshot_reports_zero_hidden_failures() -> None:
    report = TransparencyReport()
    report.decisions.record(
        actor="u",
        question="q",
        chosen="c",
        rationale="r",
        expected_benefit="b",
    )
    snapshot = report.snapshot()
    assert snapshot["hidden_failures"] == 0
    assert len(snapshot["decisions"]) == 1
    assert snapshot["failure_count"] == 0


SECRET = "sk-" + "a" * 32


def test_exported_free_text_is_redacted_but_storage_is_not() -> None:
    ledger = DecisionLedger()
    decision = ledger.record(
        actor="tester",
        question=f"can I use {SECRET}?",
        chosen="yes",
        rationale=f"the key {SECRET} was pasted in",
        expected_benefit="a result",
        options=[f"use {SECRET}", "other"],
    )
    ledger.resolve(decision.decision_id, outcome="success", actual_benefit=f"used {SECRET}")

    served = decision.to_dict()

    assert SECRET not in str(served)
    assert "[REDACTED]" in served["question"]
    assert "[REDACTED]" in served["rationale"]
    assert "[REDACTED]" in served["actual_benefit"]
    assert served["options"][1] == "other"
    # The stored object is untouched, so internal reporting is unchanged.
    assert SECRET in decision.question
    assert decision.outcome == "success"


def test_failure_export_redacts_free_text() -> None:
    ledger = FailureLedger()
    with pytest.raises(ValueError):
        with ledger.guard(component="x", what="boom", impact="none"):
            raise ValueError(f"auth failed with {SECRET}")

    served = ledger.failures()[0].to_dict()

    assert SECRET not in str(served)
    assert "[REDACTED]" in served["why"]
    assert "auth failed" in served["why"]
    assert served["surfaced"] is True


def test_snapshot_and_benefit_report_serve_redacted_text() -> None:
    report = TransparencyReport()
    report.decisions.record(
        actor="u",
        question=f"q {SECRET}",
        chosen="c",
        rationale="r",
        expected_benefit=f"b {SECRET}",
    )
    report.failures.record(component="x", what=f"w {SECRET}", why="why", impact="i")

    snapshot = report.snapshot()

    assert SECRET not in str(snapshot)
    assert "[REDACTED]" in snapshot["decisions"][0]["question"]
    assert "[REDACTED]" in snapshot["benefit_report"][0]["expected_benefit"]
    assert "[REDACTED]" in snapshot["failures"][0]["what"]


def test_signal_collector_redacts_failure_free_text() -> None:
    """The collector reads the stored failure object, not its redacted to_dict()."""
    from genesis.evolution.signals import SignalCollector

    ledger = FailureLedger()
    ledger.record(
        component=f"svc-{SECRET}",
        what=f"bad key {SECRET}",
        why=f"auth failed with {SECRET}",
        impact=f"leaked {SECRET}",
    )

    served = SignalCollector(failure_ledger=ledger).weaknesses()[0].to_dict()

    assert SECRET not in str(served)
    assert "[REDACTED]" in served["why"]
    assert "auth failed" in served["why"]


def test_evolution_report_does_not_re_export_a_ledger_secret() -> None:
    """A failure ledger secret must not reach the report or its proposals."""
    from genesis.evolution.evolution import EvolutionAgent, EvolutionConfig
    from genesis.evolution.signals import SignalCollector

    ledger = FailureLedger()
    ledger.record(
        component="relay",
        what=f"boom {SECRET}",
        why=f"token {SECRET}",
        impact="none",
    )
    agent = EvolutionAgent(
        config=EvolutionConfig(enabled=True, persist=False),
        collector=SignalCollector(failure_ledger=ledger),
        store=None,
    )

    report = agent.observe()

    assert SECRET not in json.dumps(report.to_dict())
    assert "[REDACTED]" in report.signals[0]["why"]

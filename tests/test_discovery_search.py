"""The discovery harness contract.

What is pinned here is not that a record gets broken - it will not, most nights.
What is pinned is that the machine cannot lie about it: a network is correct only
if the 0-1 principle says so, every candidate lands in the ledger (failures
included), the budget is enforced rather than promised, and the verdict never
calls a result a discovery.
"""
from __future__ import annotations

import random

import pytest

from genesis_protocol.research.ledger import ResearchLedger
from genesis_protocol.research.search import run_campaign
from genesis_protocol.research.sorting_networks import (
    PROVEN_OPTIMAL,
    batcher,
    depth,
    proven_optimal,
    reduce_network,
    shrink,
    size,
    sorted_count,
    verify,
)


def test_verifier_accepts_a_known_good_network():
    assert verify([(0, 1), (1, 2), (0, 1)], 3)["ok"] is True


def test_verifier_rejects_a_broken_network_with_a_counterexample():
    verdict = verify([(0, 1)], 3)
    assert verdict["ok"] is False
    assert verdict["counterexample"] in {"001", "010", "011", "100", "101", "110"}


def test_verifier_rejects_a_comparator_that_is_not_i_less_than_j():
    assert verify([(2, 1)], 3)["ok"] is False
    assert verify([(0, 3)], 3)["ok"] is False


def test_batcher_verifies_for_every_width_it_claims():
    for width in range(2, 18):
        assert verify(batcher(width), width)["ok"] is True, width


def test_batcher_is_optimal_for_the_small_widths_where_it_matches():
    for width in range(2, 9):
        assert size(batcher(width)) == PROVEN_OPTIMAL[width]


def test_batcher_leaves_a_gap_at_width_16_which_is_the_point():
    assert size(batcher(16)) == 63
    assert PROVEN_OPTIMAL[16] == 60


def test_the_proven_table_stops_where_proven_values_stop():
    assert proven_optimal(17) == 71
    assert proven_optimal(18) is None
    assert proven_optimal(40) is None


def test_sorted_count_is_full_only_for_a_correct_network():
    good = batcher(8)
    assert sorted_count(good, 8) == 1 << 8
    broken = good[:-1]
    assert sorted_count(broken, 8) < 1 << 8


def test_reduce_keeps_the_network_correct():
    reduced, removed = reduce_network(batcher(12), 12)
    assert verify(reduced, 12)["ok"] is True
    assert len(reduced) == len(batcher(12)) - removed


def test_shrink_never_returns_something_unverified():
    shrunk = shrink(batcher(10), 10, random.Random(3), attempts=5, sample=5)
    assert verify(shrunk, 10)["ok"] is True
    assert len(shrunk) <= len(batcher(10))


def test_depth_counts_parallel_layers_not_comparators():
    assert depth([(0, 1)], 2) == 1
    assert depth([(0, 1), (2, 3)], 4) == 1
    assert depth([(0, 1), (1, 2)], 3) == 2


def test_campaign_records_every_candidate_in_the_ledger(tmp_path):
    ledger = ResearchLedger(str(tmp_path / "ledger.jsonl"))
    result = run_campaign(
        object_name="sorting-network",
        width=4,
        generator=lambda i: [(0, 1), (1, 2), (2, 3)],
        verifier=lambda net: verify(net, 4),
        scorer=len,
        max_candidates=3,
        time_budget_s=30,
        ledger=ledger,
        baseline_size=6,
        proven=5,
    )
    assert result.tried == 3
    assert len(ledger.entries(cycle_id=result.campaign_id, kind="candidate")) == 3
    assert ledger.verify()["ok"] is True
    assert result.ledger_ok is True


def test_campaign_stops_at_the_candidate_cap(tmp_path):
    ledger = ResearchLedger(str(tmp_path / "ledger.jsonl"))
    result = run_campaign(
        object_name="sorting-network",
        width=3,
        generator=lambda i: [(0, 1), (1, 2), (0, 1)],
        verifier=lambda net: verify(net, 3),
        scorer=len,
        max_candidates=2,
        time_budget_s=30,
        ledger=ledger,
    )
    assert result.tried == 2


def test_campaign_stops_at_the_time_budget(tmp_path):
    ledger = ResearchLedger(str(tmp_path / "ledger.jsonl"))
    result = run_campaign(
        object_name="sorting-network",
        width=3,
        generator=lambda i: [(0, 1), (1, 2), (0, 1)],
        verifier=lambda net: verify(net, 3),
        scorer=len,
        max_candidates=100,
        time_budget_s=0,
        ledger=ledger,
    )
    assert result.tried == 0
    assert "time budget" in result.stopped_because


def test_a_broken_candidate_is_rejected_not_skipped(tmp_path):
    ledger = ResearchLedger(str(tmp_path / "ledger.jsonl"))

    def explode(_candidate):
        raise ValueError("bad candidate")

    result = run_campaign(
        object_name="sorting-network",
        width=3,
        generator=lambda i: "nonsense",
        verifier=explode,
        scorer=len,
        max_candidates=2,
        time_budget_s=30,
        ledger=ledger,
    )
    assert result.rejected == 2
    assert result.verified == 0
    assert result.best is None
    assert "nothing is claimed" in result.verdict()


def test_the_verdict_never_calls_a_result_a_discovery(tmp_path):
    ledger = ResearchLedger(str(tmp_path / "ledger.jsonl"))
    result = run_campaign(
        object_name="sorting-network",
        width=3,
        generator=lambda i: [(0, 1), (1, 2), (0, 1)],
        verifier=lambda net: verify(net, 3),
        scorer=len,
        max_candidates=1,
        time_budget_s=30,
        ledger=ledger,
        proven=3,
    )
    text = result.verdict().lower()
    assert "discovery" not in text
    assert "reproduction, not a new record" in text


def test_improvement_is_measured_against_the_baseline(tmp_path):
    ledger = ResearchLedger(str(tmp_path / "ledger.jsonl"))
    result = run_campaign(
        object_name="sorting-network",
        width=3,
        generator=lambda i: [(0, 1), (1, 2), (0, 1)],
        verifier=lambda net: verify(net, 3),
        scorer=len,
        max_candidates=1,
        time_budget_s=30,
        ledger=ledger,
        baseline_size=9,
    )
    assert result.improved_on_baseline is True
    assert result.matches_proven_optimal is False


def test_a_generator_may_not_verify_its_own_candidates(tmp_path):
    ledger = ResearchLedger(str(tmp_path / "ledger.jsonl"))

    def same(candidate):
        return {"ok": True, "reason": "trust me"}

    with pytest.raises(ValueError):
        run_campaign(object_name="x", width=3, generator=same, verifier=same,
                     max_candidates=1, ledger=ledger)


def test_negative_budgets_are_refused(tmp_path):
    ledger = ResearchLedger(str(tmp_path / "ledger.jsonl"))
    with pytest.raises(ValueError):
        run_campaign(object_name="x", width=3, generator=lambda i: [], verifier=lambda c: {"ok": False},
                     max_candidates=-1, ledger=ledger)
    with pytest.raises(ValueError):
        run_campaign(object_name="x", width=3, generator=lambda i: [], verifier=lambda c: {"ok": False},
                     time_budget_s=-1, ledger=ledger)

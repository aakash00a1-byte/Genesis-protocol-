"""A bounded search that records every candidate, including the failures.

The loop is deliberately dull: ask a generator for a candidate, let a verifier
that is not the generator decide, write the verdict to the append-only ledger,
keep the best verified one. Nothing here invents a result, and nothing here
calls one a discovery - that word belongs to whoever reproduces the result
outside this process.

Two limits are enforced rather than promised: a candidate cap and a wall-clock
cap. A search that ignores its budget is the failure mode this exists to avoid,
because an unbounded loop on a metered API is how a project runs out of money.
"""
from __future__ import annotations

import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

from genesis_protocol.research.ledger import ResearchLedger

Generator = Callable[[int], object]
Verifier = Callable[[object], dict]
Scorer = Callable[[object], int]


@dataclass
class CampaignResult:
    """What one campaign did, in numbers that can be checked against the ledger."""

    campaign_id: str
    object_name: str
    width: int
    tried: int = 0
    verified: int = 0
    rejected: int = 0
    best_size: int | None = None
    best: object | None = None
    baseline_size: int | None = None
    proven_optimal: int | None = None
    stopped_because: str = "candidates exhausted"
    ledger_entries: int = 0
    ledger_ok: bool = True
    failures: list[str] = field(default_factory=list)

    @property
    def improved_on_baseline(self) -> bool:
        return (self.best_size is not None and self.baseline_size is not None
                and self.best_size < self.baseline_size)

    @property
    def matches_proven_optimal(self) -> bool:
        return (self.best_size is not None and self.proven_optimal is not None
                and self.best_size == self.proven_optimal)

    def verdict(self) -> str:
        """One honest sentence. Never says "discovery"."""
        if self.best_size is None:
            return (f"no verified candidate in {self.tried} tries; "
                    f"nothing is claimed about {self.object_name}")
        parts = [f"best verified {self.object_name} of width {self.width}: size {self.best_size}"]
        if self.proven_optimal is not None:
            if self.matches_proven_optimal:
                parts.append("equal to the proven optimum (reproduction, not a new record)")
            else:
                parts.append(f"proven optimum is {self.proven_optimal}, so not a record")
        else:
            parts.append("no proven optimum is tabulated here, so this is not a record claim")
        if self.improved_on_baseline:
            parts.append(f"better than the {self.baseline_size} baseline")
        return "; ".join(parts)


def run_campaign(
    *,
    object_name: str,
    width: int,
    generator: Generator,
    verifier: Verifier,
    scorer: Scorer | None = None,
    max_candidates: int = 50,
    time_budget_s: float = 600.0,
    ledger: ResearchLedger | None = None,
    campaign_id: str | None = None,
    baseline_size: int | None = None,
    proven: int | None = None,
) -> CampaignResult:
    """Run one bounded search. The generator cannot verify its own output."""
    if max_candidates < 0:
        raise ValueError("max_candidates must not be negative")
    if time_budget_s < 0:
        raise ValueError("time_budget_s must not be negative")
    if generator is verifier:  # pragma: no cover - defensive, same rule as research.verification
        raise ValueError("a generator may not verify its own candidates")

    campaign = campaign_id or f"search-{uuid.uuid4().hex[:12]}"
    result = CampaignResult(
        campaign_id=campaign,
        object_name=object_name,
        width=int(width),
        baseline_size=baseline_size,
        proven_optimal=proven,
    )
    book = ledger if ledger is not None else ResearchLedger()
    started = time.monotonic()

    book.append(campaign, "campaign_start", {
        "object": object_name, "width": int(width),
        "max_candidates": int(max_candidates), "time_budget_s": float(time_budget_s),
        "baseline_size": baseline_size, "proven_optimal": proven,
    })

    candidates: Iterator[object] = iter(generator(i) for i in range(max_candidates))
    while result.tried < max_candidates:
        if time.monotonic() - started >= time_budget_s:
            result.stopped_because = f"time budget of {time_budget_s:g}s reached"
            break
        try:
            candidate = next(candidates)
        except StopIteration:
            result.stopped_because = "generator exhausted"
            break

        result.tried += 1
        try:
            verdict = verifier(candidate)
        except Exception as exc:  # a broken candidate is a rejected candidate
            result.rejected += 1
            result.failures.append(f"{type(exc).__name__}: {exc}")
            book.append(campaign, "candidate", {
                "index": result.tried, "verified": False,
                "reason": f"verifier raised {type(exc).__name__}", "candidate": repr(candidate),
            })
            continue

        ok = bool(verdict.get("ok"))
        score = scorer(candidate) if (ok and scorer is not None) else None
        book.append(campaign, "candidate", {
            "index": result.tried, "verified": ok,
            "reason": verdict.get("reason", ""), "score": score,
            "counterexample": verdict.get("counterexample"),
            "candidate": repr(candidate),
        })

        if not ok:
            result.rejected += 1
            continue
        result.verified += 1
        if score is not None and (result.best_size is None or score < result.best_size):
            result.best_size = score
            result.best = candidate

    book.append(campaign, "campaign_end", {
        "tried": result.tried, "verified": result.verified, "rejected": result.rejected,
        "best_size": result.best_size, "stopped_because": result.stopped_because,
        "verdict": result.verdict(),
    })
    result.ledger_entries = len(book.entries(cycle_id=campaign))
    result.ledger_ok = bool(book.verify()["ok"])
    return result

"""Reproducibility: run the same measurement again and compare, or do not claim it.

A number produced once is an anecdote. Reproducibility here means: the same
declared procedure, run again from the same recorded inputs, returns the same
value within a stated tolerance.

One distinction the code refuses to blur: **repeatability is not independence**.
Three runs of one model establish that the model is deterministic, not that it
is right; the independent check is a different method (see
``verification.CrossMethodVerifier``). Every report carries that note so a
reader cannot mistake the two.
"""
from __future__ import annotations

import platform
import sys
from collections.abc import Callable
from dataclasses import dataclass


class ReproducibilityError(ValueError):
    """The reproducibility check cannot be performed as asked."""


@dataclass(frozen=True)
class ReproducibilityReport:
    """The outcome of re-running a measurement."""

    runs: int
    values: tuple[float, ...]
    spread: float
    tolerance: float
    repeatable: bool
    reason: str
    environment: dict

    @property
    def deterministic(self) -> bool:
        return self.spread == 0.0

    def to_dict(self) -> dict:
        return {
            "runs": self.runs,
            "values": list(self.values),
            "spread": self.spread,
            "tolerance": self.tolerance,
            "repeatable": self.repeatable,
            "deterministic": self.deterministic,
            "reason": self.reason,
            "environment": dict(self.environment),
            "note": (
                "repeatability across runs of one procedure is not independent "
                "evidence; independence needs a second method or a second source"
            ),
        }


def environment_fingerprint(extra: dict | None = None) -> dict:
    """The parts of the environment that can change a numeric result."""
    fingerprint = {
        "python": sys.version.split()[0],
        "implementation": platform.python_implementation(),
        "platform": platform.platform(),
        "machine": platform.machine(),
    }
    if extra:
        fingerprint.update({key: value for key, value in extra.items() if key != "access_token"})
    return fingerprint


def check_reproducibility(
    run: Callable[[], float],
    *,
    runs: int = 3,
    tolerance: float = 0.0,
    environment: dict | None = None,
) -> ReproducibilityReport:
    """Call ``run`` ``runs`` times and compare the results.

    ``tolerance`` is absolute, in the quantity's units. A spread above it makes
    the result unrepeatable, and the reason names the spread and each value
    rather than saying "failed".
    """
    if runs < 2:
        raise ReproducibilityError(
            "a single run cannot be checked: repeat the measurement at least twice"
        )
    if tolerance < 0:
        raise ReproducibilityError("tolerance cannot be negative")
    values = tuple(float(run()) for _ in range(runs))
    spread = max(values) - min(values)
    repeatable = spread <= tolerance
    if repeatable:
        reason = (
            f"{runs} runs agree within {tolerance:g} "
            f"(spread {spread:g}, values {[round(v, 12) for v in values]})"
        )
    else:
        reason = (
            f"{runs} runs disagree by {spread:g}, above the tolerance {tolerance:g}: "
            f"values {[round(v, 12) for v in values]}"
        )
    return ReproducibilityReport(
        runs=runs,
        values=values,
        spread=spread,
        tolerance=tolerance,
        repeatable=repeatable,
        reason=reason,
        environment=environment_fingerprint(environment),
    )


__all__ = [
    "ReproducibilityError",
    "ReproducibilityReport",
    "check_reproducibility",
    "environment_fingerprint",
]

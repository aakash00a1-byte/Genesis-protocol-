"""Is this result new? The honest answer is almost always "no, or not yet".

A pipeline that can run a study will eventually produce a number nobody
expected, and the temptation is to call that a discovery. This module exists to
refuse that step. It classifies a finished result into one of a small set of
*evidence states*, each of which is checkable from the run itself:

* ``reproduction`` - the measured value matches the published value the study
  set out to reproduce. This is the strongest thing one run can claim.
* ``estimator_disagreement`` - the effect is real (significantly away from the
  no-effect value) but smaller or larger than the published magnitude. The
  likely cause is the estimator or the window, not a new law.
* ``conflicting_literature`` - the literature on the question disagrees, and so
  does this run.
* ``candidate_observation`` - a measured effect the literature does not cover.
  Worth a second, independent study. Not a discovery.
* ``unresolved_no_literature`` - nothing was retrieved. Absence of evidence is
  not novelty, and this module will not treat it as any.
* ``unresolved_no_claim`` - the measurement was never independently recomputed,
  so there is no trusted number to classify.

``novel_claim`` is always ``False``. One study by one group is not a
discovery; that verdict needs replication the pipeline cannot perform.
"""
from __future__ import annotations

from dataclasses import dataclass

from .uncertainty import Estimate

REPRODUCTION = "reproduction"
ESTIMATOR_DISAGREEMENT = "estimator_disagreement"
CONFLICTING_LITERATURE = "conflicting_literature"
CANDIDATE_OBSERVATION = "candidate_observation"
UNRESOLVED_NO_LITERATURE = "unresolved_no_literature"
UNRESOLVED_NO_CLAIM = "unresolved_no_claim"

class NoveltyError(ValueError):
    """A novelty assessment was requested with values it cannot use."""


KINDS = (REPRODUCTION, ESTIMATOR_DISAGREEMENT, CONFLICTING_LITERATURE,
         CANDIDATE_OBSERVATION, UNRESOLVED_NO_LITERATURE, UNRESOLVED_NO_CLAIM)


@dataclass(frozen=True)
class Assessment:
    """What the evidence supports saying about novelty, and why."""

    kind: str
    reason: str
    #: Always False: certification needs independent replication, not a run.
    novel_claim: bool = False
    #: Every one of these is advisory until a human reads it.
    requires_owner_review: bool = True

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise NoveltyError(f"unknown novelty kind '{self.kind}'")

    def to_dict(self) -> dict:
        return {"kind": self.kind, "reason": self.reason,
                "novel_claim": self.novel_claim,
                "requires_owner_review": self.requires_owner_review}


def assess(
    *,
    measured: Estimate | None,
    expected: float,
    tolerance: float,
    null_value: float | None = None,
    literature_records: int = 0,
    independent_origins: int = 0,
    measurement_trusted: bool = False,
    max_z: float = 3.0,
) -> Assessment:
    """Classify a finished result. Never returns a discovery.

    ``measurement_trusted`` is about the *number*: it was recomputed by a method
    the producer did not write and the two agree. It is deliberately not the
    engine's ``claim_allowed``, which also asks whether the data may support a
    claim about the world - a refutation of a published value is a real result to
    classify even though the claim it refutes is not the one that was allowed.
    """
    if not measurement_trusted or measured is None:
        return Assessment(
            UNRESOLVED_NO_CLAIM,
            "the measurement was not independently recomputed, so there is no "
            "result to classify",
        )

    gap = abs(measured.value - expected)
    if gap <= tolerance:
        return Assessment(
            REPRODUCTION,
            f"the measured value {measured.value:.6g} is within the study's tolerance "
            f"({tolerance:g}) of the published {expected:g}; this reproduces a known "
            "result and is not a new one",
        )

    significant = measured.stderr > 0 and (gap / measured.stderr) >= max_z
    if significant and null_value is not None:
        toward_null = abs(measured.value - null_value) < gap
        if toward_null:
            return Assessment(
                ESTIMATOR_DISAGREEMENT,
                f"the effect is real ({measured.value:.6g} ± {measured.stderr:.3g}, "
                f"{gap / measured.stderr:.1f} sigma from the published {expected:g}) but "
                f"smaller than published and closer to the no-effect value {null_value:g}; "
                "the likely cause is the estimator or the window, not a new law",
            )
        return Assessment(
            CANDIDATE_OBSERVATION,
            f"the effect is real and larger than the published {expected:g} by "
            f"{gap:.6g} ({gap / measured.stderr:.1f} sigma); this is a candidate "
            "observation for an independent study, not a discovery",
        )

    if literature_records == 0:
        return Assessment(
            UNRESOLVED_NO_LITERATURE,
            f"the measurement differs from the expected {expected:g} by {gap:.6g}, but no "
            "literature was retrieved for this question; absence of evidence is not "
            "novelty, so nothing is claimed",
        )

    if independent_origins >= 2:
        return Assessment(
            CONFLICTING_LITERATURE,
            f"the measurement ({measured.value:.6g} ± {measured.stderr:.3g}) does not match "
            f"the published {expected:g}, and {independent_origins} independent literature "
            "origins are on record; report the disagreement rather than resolve it here",
        )
    return Assessment(
        CANDIDATE_OBSERVATION,
        f"the measurement ({measured.value:.6g} ± {measured.stderr:.3g}) is outside the "
        f"tolerance around {expected:g}, but the difference is not significant against "
        "its own uncertainty; treat it as an observation to refine, not a result",
    )


__all__ = ["Assessment", "KINDS", "NoveltyError", "assess", "CANDIDATE_OBSERVATION",
           "CONFLICTING_LITERATURE", "ESTIMATOR_DISAGREEMENT", "REPRODUCTION",
           "UNRESOLVED_NO_CLAIM", "UNRESOLVED_NO_LITERATURE"]

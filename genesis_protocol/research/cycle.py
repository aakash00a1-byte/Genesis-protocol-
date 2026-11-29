"""The research cycle, as an ordered gate rather than a checklist.

    question -> literature -> hypothesis -> model -> experiment
             -> measurement -> verification -> report

Each stage must be completed in order, with evidence, and the cycle refuses to
move on without it. The two gates that matter most:

* **verification** needs a checker result that passed *and* is independent of
  whatever produced the result. A result checking itself is not verification.
* **report** needs a verified result. There is no path to a report that skips
  verification, so there is no path to a claim that skips it either.

Every transition is appended to the ledger, so the history of a cycle is
reconstructible. Nothing here executes code or calls a model: it decides whether
the evidence on hand is enough to advance, and says no when it is not.
"""
from __future__ import annotations

from collections.abc import Sequence

from .ledger import ResearchLedger
from .verification import VerificationNotExecutedError, VerificationResult

STAGES: Sequence[str] = (
    "question",
    "literature",
    "hypothesis",
    "model",
    "experiment",
    "measurement",
    "verification",
    "report",
)

#: What each stage must supply. Empty tuple means "any non-empty evidence".
REQUIRED: dict[str, Sequence[str]] = {
    "question": ("question", "why_it_matters"),
    "literature": ("sources", "summary"),
    "hypothesis": ("statement", "falsifiable_test"),
    "model": ("formalism", "prediction"),
    "experiment": ("design", "procedure"),
    "measurement": ("observations", "units"),
    "verification": ("verification",),
    "report": ("path", "summary"),
}


class ResearchError(ValueError):
    """Base class for a refused research transition."""


class StageOrderError(ResearchError):
    """A stage was attempted out of order."""


class MissingEvidenceError(ResearchError):
    """A stage was attempted without its required evidence."""


class VerificationRequiredError(ResearchError):
    """A claim was attempted without an independent, passing check."""


def _missing(stage: str, evidence: dict) -> list[str]:
    gaps = []
    for key in REQUIRED.get(stage, ()):
        value = evidence.get(key)
        if value is None:
            gaps.append(key)
        elif isinstance(value, (str, list, tuple, dict)) and len(value) == 0:
            gaps.append(key)
    return gaps


class ResearchCycle:
    """One research question, advanced stage by stage."""

    def __init__(self, cycle_id: str, ledger: ResearchLedger | None = None):
        self.id = cycle_id
        self.ledger = ledger or ResearchLedger()
        self.completed: list[str] = []
        self.records: dict[str, dict] = {}
        #: The typed result set only by a verification stage that re-executed its
        #: recomputation. ``records`` is a plain dict a caller can edit; a claim
        #: reads this instead, so editing the record grants nothing.
        self._verification: VerificationResult | None = None
        self.ledger.append(self.id, "cycle_opened", {"stages": list(STAGES)})

    # -- state --------------------------------------------------------------
    @property
    def stage(self) -> str:
        return STAGES[len(self.completed)] if len(self.completed) < len(STAGES) else "done"

    def status(self) -> dict:
        blockers: list[str] = []
        if self.stage != "done":
            blockers = list(REQUIRED.get(self.stage, ()))
        return {
            "cycle": self.id,
            "stage": self.stage,
            "completed": list(self.completed),
            "next_requires": blockers,
            "verified": self._has_verified_result(),
            "ledger": self.ledger.verify(),
        }

    # -- transitions --------------------------------------------------------
    def advance(self, stage: str, **evidence) -> dict:
        """Complete ``stage`` with ``evidence``, or refuse and say why."""
        if stage not in STAGES:
            raise StageOrderError(f"unknown stage '{stage}'")
        expected = self.stage
        if expected == "done":
            raise StageOrderError("the cycle is complete; start a new one")
        if stage != expected:
            raise StageOrderError(
                f"stage '{stage}' attempted out of order; expected '{expected}'"
            )
        if stage == "verification":
            # Checked by hand rather than by ``_missing``: the requirement is a
            # re-executable result, and the refusal should say so.
            evidence = {"verification": self._require_independent_check(evidence)}
        else:
            gaps = _missing(stage, evidence)
            if gaps:
                raise MissingEvidenceError(
                    f"stage '{stage}' needs {', '.join(gaps)}"
                )
        if stage == "report" and not self._has_verified_result():
            raise VerificationRequiredError(
                "a report requires a verified result; run the verification stage first"
            )

        record = {"stage": stage, "evidence": dict(evidence)}
        self.records[stage] = record
        self.completed.append(stage)
        self.ledger.append(self.id, f"stage:{stage}", record)
        return record

    # -- helpers ------------------------------------------------------------
    def _require_independent_check(self, evidence: dict) -> VerificationResult:
        """Accept a verification only if it can be re-executed here.

        Booleans are not evidence. The stage takes a ``VerificationResult``, and
        this method runs its recomputation again over the recorded evidence. A
        result that carries no recomputation, or whose recomputation does not
        reproduce, is refused - so ``{"passed": True, "independent": True}`` and
        a hand-built result with a stored flag are both dead ends.
        """
        if "verification" not in evidence:
            raise VerificationRequiredError(
                "the verification stage takes a VerificationResult; booleans such "
                "as passed/independent are not evidence of a check")
        result = evidence["verification"]
        if not isinstance(result, VerificationResult):
            raise VerificationRequiredError(
                f"a verification result is required, not {type(result).__name__}")
        if not result.passed:
            raise VerificationRequiredError("verification did not pass")
        if not result.independent:
            raise VerificationRequiredError(
                "verification must be independent of whatever produced the result: "
                "a different actor, a different method and a real recomputation")
        try:
            result.rerun()
        except VerificationNotExecutedError as exc:
            raise VerificationRequiredError(
                f"the recomputation could not be re-executed: {exc}") from exc
        self._verification = result
        return result

    def _has_verified_result(self) -> bool:
        result = self._verification
        if result is None:
            return False
        try:
            result.rerun()
        except VerificationNotExecutedError:
            return False
        return bool(result.passed and result.independent)

    # -- claims -------------------------------------------------------------
    def can_claim_discovery(self) -> dict:
        """A discovery claim needs a written report *and* a verified result."""
        has_report = "report" in self.records
        verified = self._has_verified_result()
        return {
            "claim_allowed": bool(has_report and verified),
            "report_written": has_report,
            "verified": verified,
            "reason": ("report written and result independently verified"
                       if has_report and verified else
                       "no claim: " + ("report missing" if not has_report else "result not verified")),
        }

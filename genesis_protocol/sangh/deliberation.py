"""Deliberation: several models answer, and the answer is decided by evidence.

The rule this module exists to enforce: **agreement is not proof.** Five models
saying the same thing is one hypothesis repeated five times, not five pieces of
evidence. So a deliberation has exactly three outcomes:

* ``resolved_by_evidence`` - at least one analysis carries a verification that
  passed *and* was independent, and the verified analyses do not contradict each
  other. One verified analysis beats any number of unverified votes.
* ``consensus_unverified`` - everyone agrees and nobody verified it. Recorded as
  agreement, flagged ``owner_required``, never called true.
* ``unresolved`` - they disagree and nothing verified. The disagreement is
  recorded verbatim so it cannot be averaged away.

``is_proof`` is ``False`` in every outcome, including the first: a passed check
is support, and support is not proof.

Independence comes from ``ai/independence.assess``: members sharing an upstream
count once, and that is reported rather than hidden.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from genesis_protocol.ai.council import answer_similarity
from genesis_protocol.ai.independence import assess, provider_family
from genesis_protocol.research.verification import (
    VerificationNotExecutedError,
    VerificationResult,
)

RESOLVED_BY_EVIDENCE = "resolved_by_evidence"
CONSENSUS_UNVERIFIED = "consensus_unverified"
UNRESOLVED = "unresolved"

AGREEMENT_THRESHOLD = 0.6


@dataclass
class Analysis:
    """One member's contribution, with whatever evidence it brought."""

    member_id: str
    provider: str
    model: str
    content: str = ""
    confidence: float = 0.0
    sources: list[str] = field(default_factory=list)
    error: str | None = None
    #: The canonical research verification result. Not a dict: a mapping with
    #: ``passed``/``independent`` keys is an assertion by whoever wrote it, while
    #: a ``VerificationResult`` derives both and can be re-executed.
    verification: VerificationResult | None = None

    @property
    def family(self) -> str:
        return provider_family(self.provider, self.model)

    @property
    def usable(self) -> bool:
        return self.error is None and bool(self.content.strip())

    @property
    def verified(self) -> bool:
        """True only for a re-executable result from the research verifier.

        Delegates to the module-level :func:`is_evidence`, so a subclass that
        overrides this property cannot talk the resolver into counting it.

        A dict - even one naming a checker, a producer and a method - is refused:
        those strings are caller-populated, and ``{"passed": true}`` is a claim
        about a check, not the check. ``passed`` and ``independent`` are derived
        properties on the canonical result, and ``rerun()`` proves the
        recomputation actually runs over the recorded evidence.
        """
        return is_evidence(self)

    def to_dict(self) -> dict:
        return {
            "member_id": self.member_id, "provider": self.provider,
            "model": self.model, "family": self.family,
            "content": self.content, "confidence": self.confidence,
            "sources": list(self.sources), "error": self.error,
            "verification": (self.verification.to_dict()
                             if isinstance(self.verification, VerificationResult) else {}),
            "verified": self.verified,
        }


def is_evidence(analysis: object) -> bool:
    """Whether ``analysis`` carries evidence, judged by the canonical rule.

    The check is a module function taking ``object`` on purpose: it verifies the
    type, then reads ``verification`` directly. An impostor object that merely
    answers ``verified = True`` is not evidence, and neither is a subclass that
    overrides the property.
    """
    if not isinstance(analysis, Analysis):
        return False
    result = analysis.verification
    if not isinstance(result, VerificationResult):
        return False
    if not (result.passed and result.independent):
        return False
    try:
        result.rerun()
    except VerificationNotExecutedError:
        return False
    return True


@dataclass
class Resolution:
    task_id: str
    status: str
    answer: str = ""
    winner: str = ""
    agreement: float = 0.0
    independence: dict = field(default_factory=dict)
    disagreement: list[dict] = field(default_factory=list)
    owner_required: bool = True
    is_proof: bool = False          # never true; kept explicit
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "task_id": self.task_id, "status": self.status, "answer": self.answer,
            "winner": self.winner, "agreement": round(self.agreement, 3),
            "independence": dict(self.independence),
            "disagreement": list(self.disagreement),
            "owner_required": self.owner_required, "is_proof": self.is_proof,
            "reasons": list(self.reasons),
        }


class Deliberation:
    """Collect analyses for one task, then resolve them on the evidence."""

    def __init__(self, task_id: str) -> None:
        if not task_id.strip():
            raise ValueError("a deliberation needs a task id")
        self.task_id = task_id
        self.analyses: list[Analysis] = []

    def add(self, analysis: Analysis) -> Analysis:
        if not isinstance(analysis, Analysis):
            raise ValueError(
                f"a deliberation takes Analysis objects, not {type(analysis).__name__}")
        if any(a.member_id == analysis.member_id for a in self.analyses):
            raise ValueError(f"member '{analysis.member_id}' already answered this task")
        self.analyses.append(analysis)
        return analysis

    def _disagreements(self, usable: list[Analysis]) -> list[dict]:
        pairs = []
        for i, left in enumerate(usable):
            for right in usable[i + 1:]:
                similarity = answer_similarity(left.content, right.content)
                if similarity < AGREEMENT_THRESHOLD:
                    pairs.append({
                        "left": left.member_id, "right": right.member_id,
                        "similarity": round(similarity, 3),
                        "left_excerpt": left.content[:200],
                        "right_excerpt": right.content[:200],
                    })
        return pairs

    def resolve(self) -> Resolution:
        usable = [a for a in self.analyses if a.usable]
        if not usable:
            return Resolution(
                self.task_id, UNRESOLVED,
                reasons=["no usable member answered; there is nothing to resolve"],
                independence={"is_evidence": False, "requires_independent_check": True})

        assessment = assess(usable)
        verified = [a for a in usable if is_evidence(a)]

        if len(verified) == 1:
            winner = verified[0]
            dissent = self._disagreements(usable)
            reasons = [
                f"{winner.member_id} brought an independent verification that passed",
                f"{len(usable)} member(s) answered, {len(usable) - len(verified)} without evidence",
                "evidence decided this, not the count",
            ]
            if dissent:
                reasons.append(
                    f"{len(dissent)} pair(s) disagree with the verified answer; the "
                    "disagreement is recorded, not discarded")
            return Resolution(
                self.task_id, RESOLVED_BY_EVIDENCE, answer=winner.content,
                winner=winner.member_id, agreement=assessment.agreement,
                independence=assessment.to_dict(), owner_required=False,
                disagreement=dissent, reasons=reasons)

        if len(verified) > 1:
            pairwise = [answer_similarity(a.content, b.content)
                        for i, a in enumerate(verified) for b in verified[i + 1:]]
            if pairwise and min(pairwise) < AGREEMENT_THRESHOLD:
                return Resolution(
                    self.task_id, UNRESOLVED, agreement=assessment.agreement,
                    independence=assessment.to_dict(),
                    disagreement=self._disagreements(verified),
                    reasons=["two independently verified analyses disagree; "
                             "escalate rather than pick one"])
            winner = max(verified, key=lambda a: a.confidence)
            return Resolution(
                self.task_id, RESOLVED_BY_EVIDENCE, answer=winner.content,
                winner=winner.member_id, agreement=assessment.agreement,
                independence=assessment.to_dict(), owner_required=False,
                reasons=[f"{len(verified)} independently verified analyses agree"])

        if assessment.agreement >= 0.999 and len(usable) > 1:
            return Resolution(
                self.task_id, CONSENSUS_UNVERIFIED, answer=usable[0].content,
                winner=usable[0].member_id, agreement=assessment.agreement,
                independence=assessment.to_dict(), owner_required=True,
                reasons=[
                    f"{len(usable)} member(s) agree, none verified the result",
                    f"{assessment.distinct_families} independent family/families; "
                    "agreement is not evidence",
                    "an independent check is still required before this is used",
                ])

        return Resolution(
            self.task_id, UNRESOLVED, agreement=assessment.agreement,
            independence=assessment.to_dict(),
            disagreement=self._disagreements(usable),
            reasons=["members disagree and none brought a verification",
                     f"{assessment.distinct_families} independent family/families"])

    def to_dict(self) -> dict:
        return {"task_id": self.task_id,
                "analyses": [a.to_dict() for a in self.analyses],
                "resolution": self.resolve().to_dict()}

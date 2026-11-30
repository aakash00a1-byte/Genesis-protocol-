"""Bridge from the existing council to the Sangh, so nothing is rebuilt twice.

``ai/council.LLMCouncil`` already asks several providers and returns one
``CouncilResult`` with a ``members`` list. Sangh's job is different: keep each
member's identity, decide on evidence rather than on the council's own vote, and
record the outcome. This adapter is the join.

It is deliberately one-way and pure: no network, no provider call, so it can be
tested with a fabricated ``CouncilResult``.
"""

from __future__ import annotations

from genesis_protocol.ai.council import CouncilResult

from .deliberation import Analysis, Deliberation, Resolution


def analyses_from_council(result: CouncilResult) -> list[Analysis]:
    """Turn each council member into a Sangh analysis, keeping identity."""
    return [
        Analysis(
            member_id=f"{member.provider}/{member.model}",
            provider=member.provider,
            model=member.model,
            content=member.content or "",
            confidence=float(getattr(member, "score", 0.0) or 0.0),
            error=member.error,
        )
        for member in result.members
    ]


def deliberation_from_council(task_id: str, result: CouncilResult) -> Deliberation:
    deliberation = Deliberation(task_id)
    for analysis in analyses_from_council(result):
        deliberation.add(analysis)
    return deliberation


def resolve_council(task_id: str, result: CouncilResult) -> Resolution:
    """Resolve a council result on the evidence rule, not the council's vote."""
    return deliberation_from_council(task_id, result).resolve()


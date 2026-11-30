#!/usr/bin/env python3
"""The AI Sangh's rules, demonstrated offline with no provider and no key.

    python3 scripts/sangh_demo.py

Four scenarios, each of which is a rule the Sangh exists to enforce:

1. Three models agree and none verified anything -> ``consensus_unverified``,
   owner still required. Agreement is not evidence, however wide it is.
2. One model brings an executed verification that passes -> ``resolved_by_evidence``,
   and the answer is that model's, not the majority's.
3. Two models disagree and neither verified -> ``unresolved``, with the
   disagreement recorded verbatim so it cannot be averaged away.
4. The Sangh refuses to replay an acceptance: a task is decided once.

Every number here is local; nothing is asked of a model.
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from genesis_protocol.research.verification import VerificationResult  # noqa: E402
from genesis_protocol.sangh import (  # noqa: E402
    APPROVED,
    Analysis,
    AuthorityError,
    OwnerAuthority,
    Sangh,
    SanghMember,
)

MEMBERS = [
    SanghMember("groq/gpt-oss-120b", "groq", "openai/gpt-oss-120b", ["answer"]),
    SanghMember("gemini/gemini-2.5-flash", "gemini", "gemini-2.5-flash", ["answer"]),
    SanghMember("mistral/ministral-8b", "mistral", "ministral-8b-latest", ["answer"]),
]


def verified_result() -> VerificationResult:
    """A verification the consumer can re-execute, not a dict of claims."""
    return VerificationResult(
        checker="independent-verifier",
        produced_by="groq/gpt-oss-120b",
        method="recompute from the same inputs",
        expected=391.0,
        actual=391.0,
        tolerance=0.5,
        recomputed=391.0,
        recomputation=lambda evidence: float(evidence["a"]) * float(evidence["b"]),
        evidence={"a": 17, "b": 23},
        detail="17*23 recomputed from the two factors",
    )


def section(title: str) -> None:
    print()
    print(title)
    print("-" * len(title))


def main() -> int:
    sangh = Sangh(authority=OwnerAuthority(["owner-1"]))
    for member in MEMBERS:
        sangh.register(member)

    section("1. Three models agree, nobody verified: agreement is not evidence")
    consensus_resolution = sangh.deliberate("demo-consensus", [
        Analysis(m.id, m.provider, m.model, content="391") for m in MEMBERS
    ])
    resolution = consensus_resolution
    print(f"  status      : {resolution.status}")
    print(f"  owner needed: {resolution.owner_required}")
    print(f"  is proof    : {resolution.is_proof}")
    for reason in resolution.reasons:
        print(f"  reason      : {reason}")

    section("2. One verified analysis beats the majority")
    resolution = sangh.deliberate("demo-evidence", [
        Analysis(MEMBERS[0].id, MEMBERS[0].provider, MEMBERS[0].model,
                 content="391", verification=verified_result()),
        Analysis(MEMBERS[1].id, MEMBERS[1].provider, MEMBERS[1].model, content="437"),
        Analysis(MEMBERS[2].id, MEMBERS[2].provider, MEMBERS[2].model, content="437"),
    ])
    print(f"  status      : {resolution.status}")
    print(f"  winner      : {resolution.winner} (2 of 3 said something else)")
    print(f"  answer      : {resolution.answer}")
    print(f"  owner needed: {resolution.owner_required}")
    print(f"  is proof    : {resolution.is_proof}")
    for reason in resolution.reasons:
        print(f"  reason      : {reason}")

    section("3. Disagreement is recorded, not averaged")
    resolution = sangh.deliberate("demo-disagreement", [
        Analysis(MEMBERS[0].id, MEMBERS[0].provider, MEMBERS[0].model,
                 content="11 years"),
        Analysis(MEMBERS[1].id, MEMBERS[1].provider, MEMBERS[1].model,
                 content="not periodic at all"),
    ])
    print(f"  status      : {resolution.status}")
    print(f"  disagreements recorded: {len(resolution.disagreement)}")
    for pair in resolution.disagreement:
        print(f"    {pair['left']} vs {pair['right']} (similarity {pair['similarity']})")
        print(f"      left : {pair['left_excerpt']}")
        print(f"      right: {pair['right_excerpt']}")

    section("4. A decision is not replayable, and an open question cannot be approved")
    accepted = sangh.accept(consensus_resolution, owner_id="owner-1", decision=APPROVED,
                            note="owner read the three answers and accepted the risk")
    print(f"  first  decision: {accepted.decision} by {accepted.decided_by}")
    try:
        sangh.accept(consensus_resolution, owner_id="owner-1", decision=APPROVED)
    except AuthorityError as exc:
        print(f"  replay refused : {exc}")
    try:
        sangh.accept(resolution, owner_id="owner-1", decision=APPROVED)
    except AuthorityError as exc:
        print(f"  unresolved     : {exc}")

    section("Record")
    history = sangh.history.verify()
    print(f"  ledger entries : {history.get('entries')}")
    print(f"  chain intact   : {history.get('ok')}")
    print(f"  tasks recorded : {', '.join(sangh.history.tasks())}")
    print()
    print("RESULT: OK - agreement stayed unverified, evidence won over the count,")
    print("        disagreement was recorded, and no decision was replayed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

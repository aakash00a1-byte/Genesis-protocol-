"""Facts, assumptions, hypotheses and unknowns - kept apart on purpose.

The most common failure of a research assistant is not a wrong number, it is a
sentence that mixes all four into one confident claim. This module makes the
distinction mechanical:

* a **fact** must cite a source id that exists in the source set;
* an **assumption** must say what it would take to stop being true;
* a **hypothesis** must carry a falsifiable test;
* an **unknown** is recorded as an open question, not hidden.

A claim that cannot meet its own bar is refused, not downgraded silently.
"""

from __future__ import annotations

from dataclasses import dataclass, field

FACT = "fact"
ASSUMPTION = "assumption"
HYPOTHESIS = "hypothesis"
UNKNOWN = "unknown"
KINDS = (FACT, ASSUMPTION, HYPOTHESIS, UNKNOWN)


class ClaimError(ValueError):
    """A claim was made without the evidence its kind requires."""


@dataclass
class Claim:
    text: str
    kind: str
    sources: list[str] = field(default_factory=list)
    falsifiable_test: str = ""
    would_change_if: str = ""
    confidence: float | None = None

    def to_dict(self) -> dict:
        return {
            "text": self.text, "kind": self.kind, "sources": list(self.sources),
            "falsifiable_test": self.falsifiable_test,
            "would_change_if": self.would_change_if, "confidence": self.confidence,
        }


class ClaimSet:
    """A claim set that enforces its own rules on the way in."""

    def __init__(self, known_sources: set[str] | None = None) -> None:
        self._claims: list[Claim] = []
        self.known_sources = set(known_sources or ())

    def add(self, text: str, kind: str, *, sources: list[str] | None = None,
            falsifiable_test: str = "", would_change_if: str = "",
            confidence: float | None = None) -> Claim:
        text = (text or "").strip()
        if not text:
            raise ClaimError("a claim needs text")
        if kind not in KINDS:
            raise ClaimError(f"unknown claim kind '{kind}'; expected one of {KINDS}")
        sources = list(sources or [])

        if kind == FACT:
            if not sources:
                raise ClaimError("a fact needs at least one source; otherwise it is an assumption")
            missing = [s for s in sources if self.known_sources and s not in self.known_sources]
            if missing:
                raise ClaimError(f"a fact cites unknown source(s): {', '.join(missing)}")
        if kind == HYPOTHESIS and not falsifiable_test.strip():
            raise ClaimError("a hypothesis needs a falsifiable test")
        if kind == ASSUMPTION and not would_change_if.strip():
            raise ClaimError("an assumption must state what would make it false")

        claim = Claim(text, kind, sources, falsifiable_test.strip(),
                      would_change_if.strip(), confidence)
        self._claims.append(claim)
        return claim

    def of_kind(self, kind: str) -> list[Claim]:
        return [c for c in self._claims if c.kind == kind]

    def all(self) -> list[Claim]:
        return list(self._claims)

    def counts(self) -> dict[str, int]:
        return {kind: len(self.of_kind(kind)) for kind in KINDS}

    def to_dict(self) -> dict:
        return {"counts": self.counts(), "claims": [c.to_dict() for c in self._claims]}

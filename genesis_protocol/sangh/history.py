"""Sangh history: what was asked, who answered, what was decided - append-only.

The history is the same hash-chained ledger the research engine uses, so a
deliberation and the research it fed share one provenance chain. An edited or
deleted entry is detectable (`verify()` returns the first broken index).

It records failures too: a member that errored, a task that went unresolved, an
owner rejection. A history that only keeps successes is a brochure.
"""

from __future__ import annotations

import os

from genesis_protocol.research.ledger import ResearchLedger

DEFAULT_HISTORY_PATH = "data/sangh/history.jsonl"


class SanghHistory:
    """Append-only record of tasks, analyses and decisions."""

    def __init__(self, path: str | None = None) -> None:
        # The path is configurable so a test run does not append to the record a
        # deployment is using.
        self.ledger = ResearchLedger(
            path or os.environ.get("GLUTEN_SANGH_HISTORY", DEFAULT_HISTORY_PATH))

    def record(self, task_id: str, kind: str, payload: dict) -> dict:
        return self.ledger.append(task_id, kind, payload)

    def task(self, task_id: str) -> list[dict]:
        return self.ledger.entries(task_id)

    def export(self, task_id: str | None = None, limit: int | None = 200) -> list[dict]:
        """Entries for an API response, free text redacted (see ``ResearchLedger.export``)."""
        return self.ledger.export(cycle_id=task_id or None, limit=limit)

    def verify(self) -> dict:
        return self.ledger.verify()

    def tasks(self) -> list[str]:
        # The ledger schema calls this field ``cycle``; reading ``cycle_id`` here
        # raised KeyError on every non-empty history, which ``status()`` hit.
        return sorted({str(entry["cycle"]) for entry in self.ledger.entries()
                       if entry.get("cycle")})

    def to_dict(self) -> dict:
        return {"tasks": self.tasks(), "ledger": self.verify()}

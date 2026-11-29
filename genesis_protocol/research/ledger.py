"""Append-only, hash-chained ledger for research records.

The ledger is the memory of the research engine. It exists because a research
process that can quietly delete its failures is not a research process: the
negative results are the ones that stop the same dead end being walked twice.

Entries are chained - each carries the hash of the previous entry - so an edit,
a deletion or a reorder is detectable rather than invisible. There is no delete
method, on purpose.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import UTC, datetime

GENESIS = "0" * 64


def _canonical(payload: dict) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)


def _digest(prev_hash: str, entry: dict) -> str:
    body = {k: v for k, v in entry.items() if k != "hash"}
    return hashlib.sha256((prev_hash + _canonical(body)).encode()).hexdigest()


class ResearchLedger:
    """Append-only JSONL ledger with a hash chain."""

    def __init__(self, path: str = "data/research/ledger.jsonl"):
        self.path = path
        directory = os.path.dirname(path)
        if directory:
            os.makedirs(directory, exist_ok=True)

    # -- writes -------------------------------------------------------------
    def append(self, cycle_id: str, kind: str, payload: dict | None = None) -> dict:
        """Append one entry and return it (with its hash).

        Refuses to append to a ledger that already fails verification: writing a
        new entry on top of a corrupt chain would hide the gap behind a valid
        hash, which is worse than stopping.
        """
        verdict = self.verify()
        if not verdict["ok"]:
            raise ValueError(
                f"refusing to append to a ledger that does not verify "
                f"({verdict.get('reason')} at line {verdict.get('broken_at')})")
        entries = self.entries()
        prev = entries[-1]["hash"] if entries else GENESIS
        entry = {
            "seq": len(entries),
            "at": datetime.now(UTC).isoformat(),
            "cycle": str(cycle_id),
            "kind": str(kind),
            "payload": dict(payload or {}),
            "prev": prev,
        }
        entry["hash"] = _digest(prev, entry)
        with open(self.path, "a") as f:
            f.write(json.dumps(entry, sort_keys=True, default=str) + "\n")
        return entry

    def remove(self, *args, **kwargs):
        """Refused. A research record is permanent."""
        raise PermissionError("the research ledger is append-only; entries cannot be removed")

    # -- reads --------------------------------------------------------------
    def _read(self) -> tuple[list[dict], list[int]]:
        """Parse the file, returning the entries and the lines that would not parse.

        A line that is not JSON is reported, never skipped: dropping it silently
        makes a truncated or replaced tail verify as intact, which is the one
        failure an append-only ledger must not hide. Blank lines are allowed -
        a trailing newline is not corruption.
        """
        if not os.path.exists(self.path):
            return [], []
        entries: list[dict] = []
        unparseable: list[int] = []
        with open(self.path) as f:
            for number, line in enumerate(f):
                stripped = line.strip()
                if not stripped:
                    continue
                try:
                    entry = json.loads(stripped)
                except ValueError:
                    unparseable.append(number)
                    continue
                if not isinstance(entry, dict):
                    unparseable.append(number)
                    continue
                entries.append(entry)
        return entries, unparseable

    def entries(self, cycle_id: str | None = None,
                kind: str | None = None) -> list[dict]:
        out: list[dict] = []
        for entry in self._read()[0]:
            if cycle_id is not None and entry.get("cycle") != cycle_id:
                continue
            if kind is not None and entry.get("kind") != kind:
                continue
            out.append(entry)
        return out

    def verify(self) -> dict:
        """Check the chain. Returns ``{"ok": bool, "broken_at": int|None}``."""
        prev = GENESIS
        entries, unparseable = self._read()
        if unparseable:
            return {"ok": False, "broken_at": unparseable[0],
                    "reason": "line is not a ledger entry"}
        for index, entry in enumerate(entries):
            if entry.get("prev") != prev:
                return {"ok": False, "broken_at": index, "reason": "previous hash mismatch"}
            if entry.get("hash") != _digest(prev, entry):
                return {"ok": False, "broken_at": index, "reason": "entry hash mismatch"}
            prev = entry["hash"]
        return {"ok": True, "broken_at": None, "entries": len(entries)}

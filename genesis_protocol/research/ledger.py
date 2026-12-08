"""Append-only, hash-chained ledger for research records.

The ledger is the memory of the research engine. It exists because a research
process that can quietly delete its failures is not a research process: the
negative results are the ones that stop the same dead end being walked twice.

Entries are chained - each carries the hash of the previous entry - so an edit,
a deletion or a reorder is detectable rather than invisible. There is no delete
method, on purpose.

What the chain does and does not prove: it is an *unkeyed* SHA-256 chain, so it
catches corruption, truncation, naive splicing and anyone who edits a record
without re-hashing the rest of the file. It does not catch a writer who
deliberately recomputes every hash from the edit onward - that needs a keyed
MAC, which this ledger does not pretend to have. Do not describe it as
tamper-proof; describe it as tamper-evident against anything short of a full
rewrite by someone with write access.
"""
from __future__ import annotations

import hashlib
import json
import os
from contextlib import contextmanager
from datetime import UTC, datetime

try:  # POSIX; the ledger still works without it, just without append locking
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None

GENESIS = "0" * 64
DEFAULT_LEDGER_PATH = "data/research/ledger.jsonl"


def _canonical(payload: dict) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)


def _digest(prev_hash: str, entry: dict) -> str:
    body = {k: v for k, v in entry.items() if k != "hash"}
    return hashlib.sha256((prev_hash + _canonical(body)).encode()).hexdigest()


def _redact_text(value: str) -> str:
    from genesis_protocol.guardian.detection import _SECRET_PATTERNS

    return _SECRET_PATTERNS.sub("<redacted>", value)


def _redact_free_text(value):
    """Redact secret-shaped substrings in a payload value, recursively.

    Only strings can carry a secret, so only strings are rewritten; keys,
    numbers and the chain fields are left exactly as stored.
    """
    if isinstance(value, str):
        return _redact_text(value)
    if isinstance(value, list):
        return [_redact_free_text(item) for item in value]
    if isinstance(value, dict):
        return {key: _redact_free_text(item) for key, item in value.items()}
    return value


def _redact_entry(entry: dict) -> dict:
    """Return a served copy with every free-text field redacted.

    ``cycle`` and ``kind`` are caller-supplied strings just as the payload is,
    so they are redacted too. The chain fields (``seq``, ``at``, ``prev``,
    ``hash``) are left untouched so the copy still verifies against storage.
    """
    served = dict(entry)
    for field in ("cycle", "kind"):
        if isinstance(served.get(field), str):
            served[field] = _redact_text(served[field])
    served["payload"] = _redact_free_text(served.get("payload") or {})
    return served


class ResearchLedger:
    """Append-only JSONL ledger with a hash chain."""

    def __init__(self, path: str | None = None):
        # All research components must resolve the same configured ledger.
        # Explicit paths still win, preserving isolated tests and tooling.
        self.path = path or os.environ.get("GLUTEN_RESEARCH_LEDGER") or DEFAULT_LEDGER_PATH
        directory = os.path.dirname(self.path)
        if directory:
            os.makedirs(directory, exist_ok=True)

    # -- writes -------------------------------------------------------------
    @contextmanager
    def _locked(self):
        """Serialise read-then-append, so two writers cannot claim the same prev."""
        if fcntl is None:
            yield
            return
        handle = open(self.path, "a")
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            yield
        finally:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            finally:
                handle.close()

    def append(self, cycle_id: str, kind: str, payload: dict | None = None) -> dict:
        """Append one entry and return it (with its hash).

        Refuses to append to a ledger that already fails verification: writing a
        new entry on top of a corrupt chain would hide the gap behind a valid
        hash, which is worse than stopping. The read, the hash and the write
        happen under an exclusive lock, because two writers that both read the
        same tail would otherwise produce two entries claiming the same prev.
        """
        with self._locked():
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
            line = json.dumps(entry, sort_keys=True, default=str) + "\n"
            with open(self.path, "a") as f:
                f.write(line)
                f.flush()
                os.fsync(f.fileno())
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

    def export(self, cycle_id: str | None = None, kind: str | None = None,
               limit: int | None = None) -> list[dict]:
        """Entries as served to a caller, with free text redacted.

        Payloads hold free text (a question, an answer, an error), and ``cycle``
        and ``kind`` are caller-supplied strings too, so a secret pasted into any
        of them would otherwise be re-served by a history or admin API. The
        stored record is not touched: only the copy handed out is redacted, so
        ``verify()`` still checks the original bytes and the chain is unchanged.
        """
        entries = self.entries(cycle_id=cycle_id, kind=kind)
        if limit is not None:
            entries = entries[-limit:] if limit > 0 else []
        return [_redact_entry(entry) for entry in entries]

    def verify(self) -> dict:
        """Check the chain. Returns ``{"ok": bool, "broken_at": int|None}``."""
        prev = GENESIS
        entries, unparseable = self._read()
        if unparseable:
            return {"ok": False, "broken_at": unparseable[0],
                    "reason": "line is not a ledger entry"}
        previous_at = ""
        for index, entry in enumerate(entries):
            if entry.get("prev") != prev:
                return {"ok": False, "broken_at": index, "reason": "previous hash mismatch"}
            if entry.get("hash") != _digest(prev, entry):
                return {"ok": False, "broken_at": index, "reason": "entry hash mismatch"}
            # seq and at are redundant with the chain, but they catch a splice that
            # was re-hashed naively: a moved or duplicated record breaks the order.
            if entry.get("seq") != index:
                return {"ok": False, "broken_at": index,
                        "reason": f"sequence number {entry.get('seq')} is not {index}"}
            at = str(entry.get("at") or "")
            if at and previous_at and at < previous_at:
                return {"ok": False, "broken_at": index, "reason": "timestamp went backwards"}
            previous_at = at or previous_at
            prev = entry["hash"]
        return {"ok": True, "broken_at": None, "entries": len(entries)}

"""Mirror the Space's ephemeral state into a private dataset repo.

The Space container has no durable disk. This keeps a copy of the files that
hold real state (users/conversations, durable memory, tasks, audit trail,
agent identities) in a private Hugging Face dataset the owner already has, so a
restart or a rebuild does not erase them.

Rules:

* **Consistent snapshots.** A live SQLite file is copied through SQLite's own
  backup API, not `shutil.copy`, so a write in flight cannot produce a torn file.
* **Never clobber.** Restore writes a file only when it is missing or empty
  locally. A newer local state is never replaced by an older remote one.
* **Never break a request.** Every public method catches its own errors and
  records them in `status()`; nothing here raises into the web app.
* **Bounded.** Files over `max_file_bytes` and payloads over `max_total_bytes`
  are skipped by name, so one runaway log cannot stall a sync.
* **Fail closed on config.** No token or no repo id means disabled, not a
  best-effort anonymous push.
"""

from __future__ import annotations

import base64
import fnmatch
import json
import logging
import os
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

logger = logging.getLogger(__name__)

# huggingface.co answers 413 Payload Too Large above roughly 10 MB for a single
# commit, and the request base64-encodes the payload (~4/3). Verified against the
# live dataset: 8 MB commits succeed, 12 MB does not. These caps were 64/96 MB,
# so every push from a grown Space failed with 413 - and the audit log grows on
# every tick, so it failed permanently.
DEFAULT_MAX_FILE_BYTES = 8 * 1024 * 1024
DEFAULT_MAX_TOTAL_BYTES = 7 * 1024 * 1024

# Most important first: without these a restart loses who can log in and what
# the loop had built. The audit log is last because it is append-only history.
PRIORITY: Tuple[str, ...] = (
    "genesis.db",
    "data/gluten_memory.db",
    "data/genesis_graph.db",
    "data/genesis_projects.db",
    "data/gluten_tasks.json",
    "data/gluten_agents.json",
    "data/gluten_agent_credentials.json",
    "data/backups/index.jsonl",
    "data/gluten_audit.jsonl",
)

# Files that may be trimmed to their tail when the payload is too large.
TAIL_FILES = ("data/gluten_audit.jsonl",)
TAIL_LINES = 20000


def _tail(blob: bytes, lines: int) -> bytes:
    """The last ``lines`` lines of a text file, byte-safe enough for audit JSONL."""
    parts = blob.splitlines(keepends=True)
    return b"".join(parts[-lines:])


DEFAULT_FILES: Tuple[str, ...] = (
    "genesis.db",
    "data/gluten_memory.db",
    "data/gluten_tasks.json",
    "data/gluten_audit.jsonl",
    "data/gluten_agents.json",
    "data/gluten_agent_credentials.json",
    # The knowledge graph and the project store are state the loop builds up over
    # hours; without them a rebuild erases everything the work loop learned.
    "data/genesis_graph.db",
    "data/genesis_projects.db",
    # Encrypted backup containers plus their index. Without these the mirror
    # restores live state but loses every verified backup the vault ever wrote,
    # because a container lives on the container disk. The suffix is
    # `recovery.vault.CONTAINER_SUFFIX` (.gbk); the index carries only metadata,
    # and without it a restored container is invisible to list_backups().
    "data/backups/*.gbk",
    "data/backups/index.jsonl",
)


# Only containers are ever deleted from the mirror. State files are the point of
# the mirror; the index is always written locally, so it is never pruned either.
PRUNABLE_PATTERNS: Tuple[str, ...] = ("data/backups/*.gbk",)


def matches_pattern(rel: str, patterns: Iterable[str]) -> bool:
    """True when a stored path is covered by one of the configured patterns."""
    return any(fnmatch.fnmatch(rel, pattern) for pattern in patterns)

API_ROOT = "https://huggingface.co"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _classify(exc: BaseException) -> str:
    """A fixed reason for a failure. Exception text stays in the log.

    The status endpoint is readable by the owner, but a raw exception message
    can carry a URL, a path or a token fragment, so it never leaves the process
    (CodeQL py/stack-trace-exposure).
    """
    if isinstance(exc, TimeoutError):
        return "timed out"
    if isinstance(exc, PermissionError):
        return "permission denied"
    name = type(exc).__name__
    code = getattr(exc, "code", None)
    if isinstance(code, int):
        return {
            401: "token rejected",
            403: "token lacks write access",
            404: "backup repo not found",
            429: "rate limited",
        }.get(code, f"http {code}")
    if isinstance(exc, OSError):
        return "network error"
    if isinstance(exc, ValueError):
        return "unreadable response"
    if isinstance(exc, KeyError):
        return "backup repo response incomplete"
    return "unexpected error"


@dataclass
class DataSyncStatus:
    enabled: bool = False
    repo: str = ""
    files: Tuple[str, ...] = DEFAULT_FILES
    last_push: Optional[str] = None
    last_pull: Optional[str] = None
    last_push_files: int = 0
    last_push_bytes: int = 0
    last_error: Optional[str] = None
    last_attempt: Optional[str] = None
    skipped: List[str] = field(default_factory=list)
    pruned: List[str] = field(default_factory=list)
    running: bool = False

    def to_dict(self) -> Dict:
        return {
            "enabled": self.enabled,
            "repo": self.repo,
            "files": list(self.files),
            "last_push": self.last_push,
            "last_pull": self.last_pull,
            "last_push_files": self.last_push_files,
            "last_push_bytes": self.last_push_bytes,
            "last_error": self.last_error,
            "last_attempt": self.last_attempt,
            "skipped": list(self.skipped),
            "pruned": list(self.pruned),
            "background": self.running,
        }


class _TransportError(RuntimeError):
    """An HTTP failure from huggingface.co, with the code kept as data."""

    def __init__(self, code: int, detail: str = "") -> None:
        super().__init__(f"http {code}: {detail[:200]}")
        self.code = code


class HFTransport:
    """The only place that talks to huggingface.co."""

    def __init__(self, token: str, repo: str, api_root: str = API_ROOT, timeout: int = 60):
        self._token = token
        self._repo = repo
        self._api = api_root.rstrip("/")
        self._timeout = timeout

    def _headers(self, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        headers = {"Authorization": f"Bearer {self._token}"}
        headers.update(extra or {})
        return headers

    def _request(self, url: str, data: Optional[bytes] = None, headers: Optional[Dict[str, str]] = None):
        import urllib.error
        import urllib.request

        req = urllib.request.Request(url, data=data, headers=self._headers(headers))
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            # The body stays in the log; the status exposes the code only.
            detail = exc.read()[:400].decode("utf-8", errors="replace")
            logger.warning("hf api %s %s -> %s: %s", req.get_method(), url, exc.code, detail)
            raise _TransportError(exc.code, detail) from exc

    def commit(self, files: Dict[str, bytes], summary: str) -> Dict:
        lines = [json.dumps({"key": "header", "value": {"summary": summary}})]
        for path, payload in files.items():
            lines.append(json.dumps({
                "key": "file",
                "value": {
                    "path": path,
                    "content": base64.b64encode(payload).decode("ascii"),
                    "encoding": "base64",
                },
            }))
        body = ("\n".join(lines) + "\n").encode("utf-8")
        url = f"{self._api}/api/datasets/{self._repo}/commit/main"
        _, raw = self._request(url, data=body, headers={"Content-Type": "application/x-ndjson"})
        return json.loads(raw or b"{}")

    def delete(self, paths: List[str], summary: str) -> Dict:
        lines = [json.dumps({"key": "header", "value": {"summary": summary}})]
        for path in paths:
            lines.append(json.dumps({"key": "deletedFile", "value": {"path": path}}))
        body = ("\n".join(lines) + "\n").encode("utf-8")
        url = f"{self._api}/api/datasets/{self._repo}/commit/main"
        _, raw = self._request(url, data=body, headers={"Content-Type": "application/x-ndjson"})
        return json.loads(raw or b"{}")

    def list_files(self) -> List[str]:
        url = f"{self._api}/api/datasets/{self._repo}/tree/main?recursive=true"
        _, raw = self._request(url)
        entries = json.loads(raw or b"[]")
        return [e["path"] for e in entries if e.get("type") == "file"]

    def download(self, path: str) -> bytes:
        url = f"{self._api}/datasets/{self._repo}/resolve/main/{path}"
        _, raw = self._request(url)
        return raw


class DataSync:
    """Snapshot, push and restore the files that hold real state."""

    def __init__(
        self,
        transport: Optional[HFTransport],
        repo: str = "",
        root: str = ".",
        files: Tuple[str, ...] = DEFAULT_FILES,
        max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
        max_total_bytes: int = DEFAULT_MAX_TOTAL_BYTES,
    ):
        self._transport = transport
        self._root = Path(root)
        self._status = DataSyncStatus(
            enabled=transport is not None and bool(repo),
            repo=repo,
            files=tuple(files),
        )
        self._max_file = max_file_bytes
        self._max_total = max_total_bytes
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    # -- status ---------------------------------------------------------
    def status(self) -> Dict:
        return self._status.to_dict()

    def enabled(self) -> bool:
        return self._status.enabled

    # -- snapshot -------------------------------------------------------
    def _sqlite_backup_bytes(self, path: Path, budget_seconds: float = 3.0) -> bytes:
        """Copy a live database through SQLite's backup API, with a deadline.

        `Connection.backup` retries on SQLITE_BUSY forever, so a writer holding
        the database would otherwise hang the sync. The copy runs in a thread
        with a budget; a lock that outlasts it is reported, not waited on.
        """
        import tempfile

        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tmp:
            tmp_path = tmp.name
        outcome: Dict[str, BaseException] = {}
        finished = threading.Event()

        def copy() -> None:
            try:
                source = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2.0)
                target = sqlite3.connect(tmp_path, timeout=2.0)
                try:
                    source.backup(target)
                finally:
                    target.close()
                    source.close()
            except BaseException as exc:  # reported to the caller below
                outcome["error"] = exc
            finally:
                finished.set()

        threading.Thread(target=copy, name="genesis-db-snapshot", daemon=True).start()
        if not finished.wait(budget_seconds):
            raise TimeoutError(f"{path.name} is locked")
        if "error" in outcome:
            raise outcome["error"]
        try:
            return Path(tmp_path).read_bytes()
        finally:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass

    def _snapshot_bytes(self, path: Path) -> bytes:
        if path.suffix == ".db":
            return self._sqlite_backup_bytes(path)
        return path.read_bytes()

    def _expand(self, patterns: Iterable[str]) -> List[str]:
        """Resolve the configured paths, expanding any glob pattern."""
        out: List[str] = []
        for pattern in patterns:
            if any(ch in pattern for ch in "*?["):
                for found in sorted(self._root.glob(pattern)):
                    if found.is_file():
                        out.append(found.relative_to(self._root).as_posix())
            else:
                out.append(pattern)
        return out

    def snapshot(self) -> Dict[str, bytes]:
        """Consistent copies of every file that exists, within the size caps."""
        payload: Dict[str, bytes] = {}
        skipped: List[str] = []
        total = 0
        # Priority order, not config order: the audit log grows without bound and
        # would otherwise crowd out the databases that a restart actually needs.
        expanded = self._expand(self._status.files)
        ordered = sorted(expanded, key=lambda rel: (PRIORITY.index(rel) if rel in PRIORITY
                                                    else len(PRIORITY), rel))
        for rel in ordered:
            path = self._root / rel
            if not path.is_file():
                continue
            try:
                size = path.stat().st_size
                if size > self._max_file:
                    if rel in TAIL_FILES:
                        data = _tail(path.read_bytes(), TAIL_LINES)
                    else:
                        skipped.append(f"{rel} (too large: {size} bytes)")
                        continue
                else:
                    data = self._snapshot_bytes(path)
            except Exception as exc:  # a locked or half-written file must not stop the rest
                skipped.append(f"{rel} (unreadable)")
                continue
            if total + len(data) > self._max_total:
                skipped.append(f"{rel} (payload cap reached)")
                continue
            payload[rel] = data
            total += len(data)
        self._status.skipped = skipped
        return payload

    # -- push -----------------------------------------------------------
    def push(self) -> Dict:
        self._status.last_attempt = _now()
        if not self._status.enabled:
            return {"ok": False, "reason": "disabled", **self._status.to_dict()}
        with self._lock:
            try:
                payload = self.snapshot()
                if not payload:
                    self._status.last_error = "nothing to back up"
                    return {"ok": False, "reason": "nothing to back up", **self._status.to_dict()}
                summary = (
                    f"genesis state: {len(payload)} file(s), "
                    f"{sum(len(v) for v in payload.values())} bytes"
                )
                saved = len(payload)
                saved_bytes = sum(len(v) for v in payload.values())
                try:
                    self._transport.commit(payload, summary)
                except Exception:
                    # One bad file must not cost the whole backup: retry one at a
                    # time and name the file the API refuses. This is also how an
                    # opaque batch 400 becomes diagnosable.
                    saved, failed = self._commit_each(payload)
                    if not saved:
                        raise
                    self._status.skipped = list(self._status.skipped) + failed
                    saved_bytes = sum(
                        len(payload[rel]) for rel in payload
                        if not any(item.startswith(f"{rel} (") for item in failed))
                    logger.info("data sync pushed %s file(s) one by one (%s refused)",
                                saved, len(failed))
                self._status.last_push = _now()
                self._status.last_push_files = saved
                self._status.last_push_bytes = saved_bytes
                self._status.last_error = None
                self._status.pruned = self._prune_remote(payload)
                logger.info("data sync pushed %s file(s)", saved)
                return {"ok": True, **self._status.to_dict()}
            except Exception as exc:
                self._status.last_error = f"push failed: {_classify(exc)}"
                logger.warning("data sync push failed: %s", exc, exc_info=True)
                return {"ok": False, "reason": self._status.last_error, **self._status.to_dict()}

    def _commit_each(self, payload: Dict[str, bytes]) -> tuple:
        """Commit file by file. Returns (saved_count, refused_names)."""
        saved = 0
        failed: List[str] = []
        for rel in sorted(payload, key=lambda r: (PRIORITY.index(r) if r in PRIORITY
                                                  else len(PRIORITY), r)):
            blob = payload[rel]
            try:
                self._transport.commit({rel: blob}, f"genesis state: {rel} ({len(blob)} bytes)")
                saved += 1
            except Exception as exc:  # noqa: BLE001 - named, not fatal
                failed.append(f"{rel} ({_classify(exc)})")
                logger.warning("data sync could not push %s: %s", rel, _classify(exc))
        return saved, failed

    def _prune_remote(self, payload: Dict[str, bytes]) -> List[str]:
        """Delete mirrored containers the vault no longer holds.

        Guarded on purpose: only containers, only after this process restored
        from the mirror, and only when the local vault still holds one. A failed
        or empty restore can therefore never delete the backups it exists to
        protect.
        """
        if not self._status.last_pull:
            return []
        if not any(matches_pattern(rel, PRUNABLE_PATTERNS) for rel in payload):
            return []
        try:
            remote = self._transport.list_files()
            stale = [path for path in remote
                     if matches_pattern(path, PRUNABLE_PATTERNS) and path not in payload]
            if not stale:
                return []
            self._transport.delete(stale, f"genesis: prune {len(stale)} container(s) the vault no longer holds")
        except Exception as exc:  # a prune failure must not fail the push
            logger.info("data sync prune skipped: %s", _classify(exc))
            return []
        logger.info("data sync pruned %s", ", ".join(stale))
        return stale

    # -- restore --------------------------------------------------------
    def pull(self) -> Dict:
        if not self._status.enabled:
            return {"ok": False, "reason": "disabled", **self._status.to_dict()}
        restored: List[str] = []
        try:
            for remote in self._transport.list_files():
                if not matches_pattern(remote, self._status.files):
                    continue
                local = self._root / remote
                if local.exists() and local.stat().st_size > 0:
                    continue  # never replace newer local state with an older copy
                data = self._transport.download(remote)
                local.parent.mkdir(parents=True, exist_ok=True)
                tmp = local.with_suffix(local.suffix + ".restore")
                tmp.write_bytes(data)
                os.replace(tmp, local)
                restored.append(remote)
            self._status.last_pull = _now()
            if restored:
                logger.info("data sync restored %s", ", ".join(restored))
            return {"ok": True, "restored": restored, **self._status.to_dict()}
        except Exception as exc:
            self._status.last_error = f"pull failed: {_classify(exc)}"
            logger.warning("data sync pull failed: %s", exc, exc_info=True)
            return {"ok": False, "reason": self._status.last_error, **self._status.to_dict()}

    # -- background -----------------------------------------------------
    def start(self, interval_seconds: int = 900, restore_first: bool = True) -> bool:
        """Restore once, then push on a timer. Returns False when disabled."""
        if not self._status.enabled or self._thread is not None:
            return False
        self._status.running = True
        self._stop.clear()

        def loop() -> None:
            if restore_first:
                try:
                    self.pull()
                except Exception:  # pull() already reports; this is belt and braces
                    pass
            while not self._stop.is_set():
                try:
                    self.push()
                except Exception:
                    pass
                self._stop.wait(max(30, interval_seconds))

        self._thread = threading.Thread(target=loop, name="genesis-data-sync", daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()
        self._thread = None
        self._status.running = False


def from_env(root: str = ".") -> DataSync:
    """Build from the environment. Disabled unless token *and* repo are set."""
    token = os.environ.get("HF_TOKEN") or os.environ.get("HUGGINGFACE_TOKEN") or ""
    repo = os.environ.get("GENESIS_BACKUP_REPO", "").strip()
    if not token or not repo:
        return DataSync(None, repo=repo, root=root)
    return DataSync(HFTransport(token, repo), repo=repo, root=root)

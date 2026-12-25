"""Push the state mirror when progress actually happens.

The HF dataset mirror runs on a timer (``GENESIS_BACKUP_INTERVAL_SECONDS``), so an
abrupt restart can lose up to one interval of work - a restart restored 2 done
tasks as 1. This hook pushes after a work-loop tick that changed something, with
a debounce, so the worst case is the debounce rather than the whole interval.

Rules: fail open (a mirror problem never breaks the loop), never push when
nothing changed, never run two pushes at once, and never raise.
"""

from __future__ import annotations

import os
import threading
import time
from typing import Any, Callable, Dict, Optional

DEFAULT_MIN_SECONDS = 120.0


def _fingerprint() -> Optional[tuple]:
    """Cheap counts that change when work is done. None means "cannot tell"."""
    counts = []
    try:
        from genesis_protocol.knowledge.graph import get_knowledge_graph

        stats = get_knowledge_graph().stats()
        counts.extend([stats["nodes"], stats["edges"]])
    except Exception:  # noqa: BLE001
        return None
    try:
        from genesis_protocol.project.store import get_project_engine

        project = (get_project_engine().stats().get("projects") or [{}])[0]
        counts.extend([project.get("done", 0), project.get("tasks", 0)])
    except Exception:  # noqa: BLE001
        return None
    return tuple(counts)


class ProgressMirror:
    """Callable observer for ``BackgroundRunner``."""

    def __init__(self, sync_getter: Optional[Callable[[], Any]] = None,
                 min_seconds: Optional[float] = None) -> None:
        self._sync_getter = sync_getter or self._from_env
        self.min_seconds = float(
            min_seconds if min_seconds is not None
            else os.getenv("GLUTEN_PROGRESS_MIRROR_SECONDS", DEFAULT_MIN_SECONDS))
        self.last_push: Optional[float] = None
        self.last_result: Dict[str, Any] = {}
        self.pushes = 0
        self._last_fingerprint: Optional[tuple] = None
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None

    @staticmethod
    def _from_env() -> Any:
        from genesis_protocol.persistence import from_env

        return from_env()

    def _sync(self) -> Optional[Any]:
        try:
            sync = self._sync_getter()
            return sync if sync is not None and sync.enabled() else None
        except Exception:  # noqa: BLE001 - an unreadable config means "not configured"
            return None

    def __call__(self, result: Optional[Dict[str, Any]] = None) -> None:
        try:
            self.maybe_push()
        except Exception:  # noqa: BLE001 - the mirror must never break the loop
            pass

    def maybe_push(self, force: bool = False) -> Dict[str, Any]:
        fingerprint = _fingerprint()
        if fingerprint is None:
            return {"pushed": False, "reason": "counts unreadable"}
        now = time.time()
        with self._lock:
            if not force and fingerprint == self._last_fingerprint:
                return {"pushed": False, "reason": "nothing changed"}
            if not force and self.last_push is not None and now - self.last_push < self.min_seconds:
                return {"pushed": False, "reason": "debounced"}
            if self._thread is not None and self._thread.is_alive():
                return {"pushed": False, "reason": "already running"}
            sync = self._sync()
            if sync is None:
                return {"pushed": False, "reason": "mirror not configured"}
            self._thread = threading.Thread(target=self._push, args=(sync, fingerprint),
                                            daemon=True, name="progress-mirror")
            self._thread.start()
        return {"pushed": True, "scheduled": True}

    def _push(self, sync: Any, fingerprint: tuple) -> None:
        try:
            outcome = sync.push()
            self.last_result = outcome if isinstance(outcome, dict) else {"ok": bool(outcome)}
        except Exception as exc:  # noqa: BLE001
            self.last_result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        with self._lock:
            self.pushes += 1
            # A failed push is not a save: the strip must not claim one.
            if self.last_result.get("ok", True):
                self.last_push = time.time()
                self._last_fingerprint = fingerprint

    def status(self) -> Dict[str, Any]:
        return {"pushes": self.pushes, "last_push": self.last_push,
                "last_ok": bool(self.last_result.get("ok", False)),
                "min_seconds": self.min_seconds, "last_result": self.last_result,
                "running": bool(self._thread and self._thread.is_alive())}


def get_progress_mirror() -> ProgressMirror:
    global _mirror
    try:
        return _mirror
    except NameError:
        _mirror = ProgressMirror()
        return _mirror

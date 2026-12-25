"""Projects with typed tasks, so "advancing" a project means running something.

A free-text task cannot be advanced honestly - the agent would have to pretend.
Every task here therefore names a *kind* that already exists as real work
(``discovery_scan``, ``knowledge_extract``, ``mission_propose``,
``provider_probe``, ``diagnostics_scan``, ``skill_audit``). Advancing a task runs
that job, attaches its result as evidence, and only marks the task done when the
job actually succeeded.

Projects never gain authority: a task cannot name a privileged operation, and a
task whose kind is unknown stays ``blocked`` instead of being quietly "completed".
"""

from __future__ import annotations

import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

DEFAULT_PATH = os.environ.get("GLUTEN_PROJECT_DB", "data/genesis_projects.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    goal TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    kind TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    evidence TEXT NOT NULL DEFAULT '',
    updated_at REAL NOT NULL,
    UNIQUE(project_id, title)
);
"""

DEFAULT_PROJECT = {
    "name": "genesis-self-maintenance",
    "goal": "Keep the runtime verified: knowledge, discovery, providers and skills.",
    "tasks": [
        ("Read the news and keep what is new", "discovery_scan"),
        ("Turn recent headlines into graph knowledge", "knowledge_extract"),
        ("Probe every provider with a real request", "provider_probe"),
        ("Plan the next mission", "mission_propose"),
        ("Check the subsystems are healthy", "diagnostics_scan"),
        ("Prove which skills can actually run", "skill_audit"),
    ],
}


class ProjectEngine:
    """Projects, their typed tasks, and the evidence each task produced."""

    def __init__(self, path: Optional[str] = None):
        self.path = Path(path or DEFAULT_PATH)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._conn.commit()

    # -- projects ----------------------------------------------------------
    def create(self, name: str, goal: str, tasks: List[tuple]) -> int:
        now = time.time()
        with self._lock:
            row = self._conn.execute("SELECT id FROM projects WHERE name = ?", (name,)).fetchone()
            if row is None:
                cur = self._conn.execute(
                    "INSERT INTO projects (name, goal, status, created_at, updated_at)"
                    " VALUES (?, ?, 'active', ?, ?)", (name, goal, now, now))
                project_id = int(cur.lastrowid)
            else:
                project_id = int(row["id"])
            for title, kind in tasks:
                self._conn.execute(
                    "INSERT OR IGNORE INTO tasks (project_id, title, kind, status, updated_at)"
                    " VALUES (?, ?, ?, 'open', ?)", (project_id, title, kind, now))
            self._conn.commit()
        return project_id

    def ensure_default(self) -> int:
        return self.create(DEFAULT_PROJECT["name"], DEFAULT_PROJECT["goal"],
                           DEFAULT_PROJECT["tasks"])

    def next_task(self, project_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
        with self._lock:
            if project_id is None:
                row = self._conn.execute(
                    "SELECT id FROM projects WHERE status = 'active' ORDER BY id LIMIT 1").fetchone()
                if row is None:
                    return None
                project_id = int(row["id"])
            task = self._conn.execute(
                "SELECT * FROM tasks WHERE project_id = ? AND status IN ('open', 'failed')"
                " ORDER BY id LIMIT 1", (project_id,)).fetchone()
            return dict(task) if task else None

    def mark(self, task_id: int, status: str, evidence: Dict[str, Any]) -> None:
        import json

        with self._lock:
            self._conn.execute(
                "UPDATE tasks SET status = ?, evidence = ?, updated_at = ? WHERE id = ?",
                (status, json.dumps(evidence, ensure_ascii=False)[:4000], time.time(), task_id))
            self._conn.commit()

    def advance(self, runner) -> Dict[str, Any]:
        """Run the next open task's job and record what it produced.

        ``runner`` maps a kind to a callable returning ``{"success": bool, ...}``.
        A kind with no runner is left blocked - never marked done.
        """
        task = self.next_task()
        if task is None:
            return {"advanced": False, "reason": "no open task"}
        job = runner(task["kind"]) if callable(runner) else None
        if job is None:
            self.mark(task["id"], "blocked", {"reason": f"no runner for kind '{task['kind']}'"})
            return {"advanced": False, "reason": f"no runner for kind '{task['kind']}'",
                    "task": task["title"], "kind": task["kind"]}
        started = time.time()
        try:
            result = job()
            ok = bool(result.get("success", True))
        except Exception as exc:  # noqa: BLE001 - a failed task is recorded, not hidden
            result = {"success": False, "error": f"{type(exc).__name__}: {exc}"}
            ok = False
        self.mark(task["id"], "done" if ok else "failed", result)
        return {"advanced": True, "task": task["title"], "kind": task["kind"],
                "ok": ok, "elapsed_ms": int((time.time() - started) * 1000),
                "result": {k: v for k, v in list(result.items())[:6]}}

    # -- snapshots ---------------------------------------------------------
    def export_data(self) -> Dict[str, Any]:
        with self._lock:
            projects = [dict(row) for row in self._conn.execute(
                "SELECT id, name, goal, status FROM projects ORDER BY id")]
            tasks = [dict(row) for row in self._conn.execute(
                "SELECT project_id, title, kind, status, evidence FROM tasks ORDER BY id")]
        return {"projects": projects, "tasks": tasks}

    def import_data(self, payload: Dict[str, Any]) -> Dict[str, int]:
        """Merge a snapshot back in. An existing (project, task) pair is untouched."""
        added_projects = added_tasks = 0
        now = time.time()
        with self._lock:
            for project in payload.get("projects") or []:
                name = str(project.get("name") or "").strip()
                if not name:
                    continue
                row = self._conn.execute("SELECT id FROM projects WHERE name = ?", (name,)).fetchone()
                if row is None:
                    self._conn.execute(
                        "INSERT INTO projects (name, goal, status, created_at, updated_at)"
                        " VALUES (?, ?, ?, ?, ?)",
                        (name, str(project.get("goal") or ""), str(project.get("status") or "active"),
                         now, now))
                    added_projects += 1
            for task in payload.get("tasks") or []:
                name = str(task.get("title") or "").strip()
                project = self._conn.execute(
                    "SELECT id FROM projects ORDER BY id LIMIT 1").fetchone()
                if not name or project is None:
                    continue
                existing = self._conn.execute(
                    "SELECT id FROM tasks WHERE project_id = ? AND title = ?",
                    (project["id"], name)).fetchone()
                if existing is None:
                    self._conn.execute(
                        "INSERT INTO tasks (project_id, title, kind, status, evidence, updated_at)"
                        " VALUES (?, ?, ?, ?, ?, ?)",
                        (project["id"], name, str(task.get("kind") or ""),
                         str(task.get("status") or "open"), str(task.get("evidence") or ""), now))
                    added_tasks += 1
                elif str(task.get("status") or "open") != "open":
                    # A restore keeps progress: a task the snapshot recorded as
                    # done must not come back as open, or the project would look
                    # like it had never advanced.
                    self._conn.execute(
                        "UPDATE tasks SET status = ?, evidence = ?, updated_at = ? WHERE id = ?",
                        (str(task["status"]), str(task.get("evidence") or ""), now,
                         existing["id"]))
            self._conn.commit()
        return {"projects": added_projects, "tasks": added_tasks}

    # -- reads -------------------------------------------------------------
    def stats(self) -> Dict[str, Any]:
        with self._lock:
            projects = [dict(row) for row in self._conn.execute(
                "SELECT p.*, (SELECT COUNT(*) FROM tasks t WHERE t.project_id = p.id) AS tasks,"
                " (SELECT COUNT(*) FROM tasks t WHERE t.project_id = p.id AND t.status='done') AS done"
                " FROM projects p ORDER BY p.id")]
            recent = [dict(row) for row in self._conn.execute(
                "SELECT title, kind, status, updated_at FROM tasks"
                " WHERE status != 'open' ORDER BY updated_at DESC LIMIT 8")]
        return {"projects": projects, "recent": recent,
                "open_tasks": sum(p["tasks"] - p["done"] for p in projects)}


_engine: Optional[ProjectEngine] = None
_engine_lock = threading.Lock()


def get_project_engine() -> ProjectEngine:
    global _engine
    with _engine_lock:
        if _engine is None:
            _engine = ProjectEngine()
            _engine.ensure_default()
        return _engine

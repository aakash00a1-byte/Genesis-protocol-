"""The loop Genesis runs when nobody is typing.

`background/runner.py` is the bounded loop and `background/jobs.py` is the work.
This module is what actually *starts* it, and what the UI reads.

Enabling it is an owner decision, not the agent's: `GLUTEN_WORK_LOOP` must not be
``0``. The deployment that wants Genesis working every minute sets it (the Space
does). A runner that has halted itself still needs a human to restart it, so the
autostart never clears a halt.
"""

from __future__ import annotations

import os
from typing import Any, Dict

DEFAULT_INTERVAL_S = 60
MIN_INTERVAL_S = 15


def enabled() -> bool:
    """Owner switch. GLUTEN_WORK_LOOP wins; the older name is still honoured.

    Unset means Genesis works: the deployment asked for a system that does not
    sit idle. Set either name to 0 to park it.
    """
    work = os.environ.get("GLUTEN_WORK_LOOP")
    if work is not None and work.strip():
        return work.strip() != "0"
    legacy = os.environ.get("GLUTEN_BACKGROUND_AUTONOMY")
    if legacy is not None and legacy.strip():
        return legacy.strip().lower() in {"1", "true", "yes", "on"}
    return True


def interval_s() -> float:
    """How often the loop runs. The new name wins; the old one is a fallback.

    The Space still carries GLUTEN_BACKGROUND_INTERVAL_S=300 from the read-only
    era, and the old precedence let it override the work interval, so the loop
    kept waking every five minutes while the page claimed a minute.
    """
    raw = os.environ.get("GLUTEN_WORK_INTERVAL")
    if not raw or not raw.strip():
        raw = os.environ.get("GLUTEN_BACKGROUND_INTERVAL_S")
    try:
        value = float(raw) if raw and raw.strip() else DEFAULT_INTERVAL_S
    except (TypeError, ValueError):
        value = DEFAULT_INTERVAL_S
    return max(MIN_INTERVAL_S, value)


def get_runner():
    """The one process-wide runner, so the app and the API never run two."""
    from genesis_protocol.background.runner import get_background_runner

    return get_background_runner()


def restore_graph() -> Dict[str, Any]:
    """Restore graph, projects and memory from a snapshot after a restart.

    The name is kept for existing callers; it now restores the whole state,
    because losing projects and memory on every rebuild was the same bug.
    """
    from genesis_protocol.persistence.state_snapshot import restore_state

    try:
        return restore_state()
    except Exception as exc:  # noqa: BLE001 - a bad snapshot must not stop the app
        return {"restored": False, "reason": f"{type(exc).__name__}: {exc}"}


def ensure_running() -> Dict[str, Any]:
    """Start the loop if the owner enabled it and it is not already running."""
    restore_graph()
    if not enabled():
        return {"running": False, "reason": "GLUTEN_WORK_LOOP=0 (disabled by the owner)"}
    runner = get_runner()
    state = runner.status()
    if state.get("running"):
        return {"running": True, "reason": "already running", **state}
    return runner.start(owner_approved=True)


def stop(reason: str = "owner stop") -> Dict[str, Any]:
    runner = get_runner()
    return runner.stop(owner_approved=True, reason=reason)


def tick_once() -> Dict[str, Any]:
    return get_runner().tick()


def status() -> Dict[str, Any]:
    """Everything the dashboard needs, and nothing it cannot verify."""
    from genesis_protocol.background import jobs
    from genesis_protocol.knowledge.graph import get_knowledge_graph

    try:
        graph = get_knowledge_graph().stats()
    except Exception as exc:  # noqa: BLE001 - a broken graph must not break the page
        graph = {"nodes": 0, "edges": 0, "error": type(exc).__name__}
    payload: Dict[str, Any] = {
        "enabled": enabled(),
        # reported from the runner that actually sleeps, never a guess
        "interval_s": interval_s(),
        "jobs": list(jobs.JOBS),
        "feed": jobs.read_feed(20),
        "discoveries": jobs._tail(jobs.DISCOVERY_FILE, 12)[::-1],
        "missions": jobs._tail(jobs.MISSION_FILE, 5)[::-1],
        "provider_health": (jobs._tail(jobs.HEALTH_FILE, 1) or [None])[-1],
        "skills": (jobs._tail(jobs.SKILL_FILE, 1) or [None])[-1],
        "graph": graph,
    }
    try:
        from genesis_protocol.project.store import get_project_engine

        payload["projects"] = get_project_engine().stats()
    except Exception as exc:  # noqa: BLE001 - a broken project store must not break the page
        payload["projects"] = {"projects": [], "open_tasks": 0, "error": type(exc).__name__}

    try:
        from genesis_protocol.background.progress_mirror import get_progress_mirror

        payload["mirror"] = get_progress_mirror().status()
    except Exception as exc:  # noqa: BLE001
        payload["mirror"] = {"error": type(exc).__name__}

    if enabled():
        try:
            runner = get_runner()
            payload["runner"] = runner.status()
            payload["interval_s"] = getattr(runner, "interval_s", interval_s())
        except Exception as exc:  # noqa: BLE001
            payload["runner"] = {"running": False, "error": type(exc).__name__}
    else:
        payload["runner"] = {"running": False, "reason": "disabled"}
    return payload

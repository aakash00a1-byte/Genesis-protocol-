"""Honest self-status: what the system is really doing, or that it is idle.

Every line here comes from a store that exists. When a store cannot be read the
report says "unknown" instead of "idle": claiming nothing is running because a
file was unreadable is exactly the fabricated reassurance this module exists to
prevent.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

ACTIVE_TASK_STATES = ("running", "pending", "paused")


def _task_path() -> str:
    return os.environ.get("GLUTEN_TASK_DB") or str(Path("data") / "gluten_tasks.json")


def _work_order_path() -> str:
    explicit = os.environ.get("GLUTEN_WORK_ORDER_QUEUE")
    if explicit:
        return explicit
    return "/tmp/telegram_task_queue.json"


def _read_tasks(user_id: int) -> Optional[List[Dict[str, Any]]]:
    """Tasks for one user, or None when the store cannot be read."""
    try:
        from genesis_protocol.agentic.tasks import TaskStore

        store = TaskStore(path=_task_path())
        records = store.list_tasks(user_id)
    except Exception:  # noqa: BLE001 - unknown is reported, never assumed
        return None
    return [
        {
            "id": r.id,
            "goal": r.goal,
            "state": r.state,
            "steps": len(r.steps),
            "error": r.error,
        }
        for r in records
    ]


def _read_work_orders() -> Optional[List[Dict[str, Any]]]:
    path = _work_order_path()
    if not Path(path).exists():
        return []
    try:
        with open(path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(raw, list):
        return None
    orders = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        orders.append(
            {
                "id": str(item.get("id", "")),
                "instruction": str(item.get("instruction", ""))[:160],
                "state": str(item.get("state", "unknown")),
            }
        )
    return orders


def collect_state(
    user_id: int = 0,
    *,
    include_work_orders: bool = True,
    mission_status: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Read the real state. Nothing here invents activity."""
    try:
        tasks = _read_tasks(user_id)
    except Exception:  # noqa: BLE001 - a raising reader is unknown, not idle
        tasks = None
    if include_work_orders:
        try:
            work_orders = _read_work_orders()
        except Exception:  # noqa: BLE001
            work_orders = None
    else:
        work_orders = []

    blockers: List[str] = []
    active: List[Dict[str, Any]] = []
    if tasks is not None:
        for task in tasks:
            if task["state"] in ACTIVE_TASK_STATES:
                active.append(task)
            if task["state"] == "failed":
                blockers.append(f"{task['goal'][:80]} (failed: {(task['error'] or 'no reason recorded')[:80]})")

    unknown: List[str] = []
    if tasks is None:
        unknown.append("task store")

    pending_orders = [
        o for o in (work_orders or []) if o["state"] in ("queued", "running")
    ]
    if work_orders is None:
        unknown.append("work order queue")

    missions = None
    if mission_status is not None:
        try:
            missions = {
                "count": int(mission_status.get("missions", 0) or 0),
                "statuses": dict(mission_status.get("by_status") or {}),
            }
        except Exception:  # noqa: BLE001
            missions = None

    if unknown:
        state = "unknown"
    elif active or pending_orders:
        state = "active"
    else:
        state = "idle"

    return {
        "state": state,
        "tasks": tasks or [],
        "active": active,
        "work_orders": pending_orders,
        "blockers": blockers,
        "missions": missions,
        "unknown": unknown,
        "sources": [
            s
            for s, ok in (
                ("task store", tasks is not None),
                ("work order queue", work_orders is not None),
                ("mission status", missions is not None),
            )
            if ok
        ],
    }


def render(state: Dict[str, Any], language: str = "hinglish") -> str:
    """Render the state as short prose. Never adds activity that is not there."""
    status = state.get("state", "unknown")
    english = language == "english"
    hindi = language == "hindi"

    if status == "unknown":
        missing = ", ".join(state.get("unknown") or []) or "state stores"
        if english:
            return (
                f"I cannot read the {missing}, so I will not claim whether "
                "something is running. No activity is being invented here."
            )
        if hindi:
            return (
                f"{missing} पढ़ा नहीं जा सका, इसलिए मैं यह दावा नहीं कर सकती कि कुछ चल रहा है "
                "या नहीं। कोई activity बनाई नहीं जा रही।"
            )
        return (
            f"{missing} padha nahi ja saka, isliye main claim nahi kar sakti ki kuch "
            "chal raha hai ya nahi. Koi activity bana kar nahi batayi ja rahi."
        )

    if status == "idle":
        blockers = state.get("blockers") or []
        tail = ""
        if blockers:
            tail = (
                " Failed earlier: " + "; ".join(blockers[:3]) + "."
                if english
                else (" पहले fail हुआ: " + "; ".join(blockers[:3]) + "।" if hindi else " Pehle fail hua: " + "; ".join(blockers[:3]) + ".")
            )
        if english:
            return (
                "Nothing is running right now - the system is idle. No task, no "
                "research cycle and no background job is active in the backend state." + tail
            )
        if hindi:
            return (
                "अभी कुछ नहीं चल रहा - system idle है। backend state में कोई task, "
                "research cycle या background job active नहीं है।" + tail
            )
        return (
            "Abhi kuch nahi chal raha - system IDLE hai. Backend state mein koi task, "
            "research cycle ya background job active nahi hai." + tail
        )

    parts: List[str] = []
    active = state.get("active") or []
    orders = state.get("work_orders") or []

    if active:
        lines = [f"{t['goal'][:90]} [{t['state']}, {t['steps']} steps]" for t in active[:3]]
        if english:
            parts.append("Active tasks: " + "; ".join(lines) + ".")
        elif hindi:
            parts.append("Active tasks: " + "; ".join(lines) + "।")
        else:
            parts.append("Active task: " + "; ".join(lines) + ".")
    if orders:
        lines = [f"'{o['instruction'][:80]}' [{o['state']}]" for o in orders[:3]]
        if english:
            parts.append("Queued work orders: " + "; ".join(lines) + ".")
        elif hindi:
            parts.append("Queued work orders: " + "; ".join(lines) + "।")
        else:
            parts.append("Queued work orders: " + "; ".join(lines) + ".")

    missions = state.get("missions")
    if missions and missions.get("count"):
        statuses = missions.get("statuses") or {}
        summary = ", ".join(f"{k}: {v}" for k, v in list(statuses.items())[:3])
        parts.append(f"Missions recorded: {missions['count']} ({summary})." if summary else f"Missions recorded: {missions['count']}.")

    if state.get("blockers"):
        parts.append(
            ("Blockers: " + "; ".join(state["blockers"][:3]) + ".")
        )

    if not parts:
        return render({**state, "state": "idle"}, language)
    return " ".join(parts)

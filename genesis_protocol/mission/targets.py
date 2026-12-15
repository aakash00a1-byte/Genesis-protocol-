"""Standing targets: the part that makes a mission run without being asked.

A mission runs when someone calls ``run_mission``. A *target* is the owner's
standing instruction - "run this goal every N minutes, at most M times a day" -
so the loop has something to do on its own.

Design notes, deliberately narrow:

* **Interval, not cron.** ``every_minutes`` needs no parser and no dependency,
  and it is the same clock the relay already uses. Cron would be a second
  scheduler with its own bugs.
* **The owner's creation of a target is the approval** for every run it spawns.
  The goal is still one allow-listed operation, and scheduled runs use a
  *narrower* operation set than an interactive run: a target may never reach a
  restricted tool (``read:``), even though the owner approved it.
* **A budget is per target per UTC day.** A target that keeps failing still
  stops at its cap; it does not retry in a tight loop.
* **Fail closed.** An unreadable store yields no targets, a missing field is a
  refusal, and a run that cannot be planned is recorded as a failure rather
  than skipped silently.
"""
from __future__ import annotations

import json
import os
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from genesis_protocol.mission.planner import utcnow

#: Operations a scheduled target may use. ``read`` is excluded on purpose: a
#: timer must not be able to touch the filesystem on its own.
SCHEDULED_OPERATIONS = frozenset({"search", "calc", "recall", "note", "task", "skills"})

#: Run outcomes that need a human. Anything else is not an alert.
FAILED_STATUSES = frozenset({"needs_attention", "blocked", "error", "empty"})

#: A failure that persists is repeated to the owner this often, so a target that
#: broke overnight is still noticed in the morning without one message per tick.
ALERT_REPEAT_SECONDS = 6 * 3600

DEFAULT_TARGETS_PATH = "data/mission_targets.json"
DEFAULT_MAX_RUNS_PER_DAY = 4
DEFAULT_EVERY_MINUTES = 360
DEFAULT_MAX_STEPS = 10


class TargetError(ValueError):
    """Raised when a target definition is not usable."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _failure_reason(report: Dict[str, Any]) -> str:
    """The first concrete reason a mission run went wrong, or "".

    A verifier returns ``reasons`` (a list) and a policy/resource refusal
    returns ``reason`` (a string). Either is more useful to the owner than the
    bare mission status.
    """
    for entry in report.get("ran", []) or []:
        if entry.get("status") not in {"failed", "blocked"}:
            continue
        why = entry.get("reasons") or entry.get("reason") or ""
        if isinstance(why, (list, tuple)):
            why = "; ".join(str(part) for part in why)
        if str(why).strip():
            return str(why).strip()
    return ""


@dataclass
class MissionTarget:
    target_id: str
    name: str
    goal: str
    every_minutes: int = DEFAULT_EVERY_MINUTES
    max_runs_per_day: int = DEFAULT_MAX_RUNS_PER_DAY
    max_steps: int = DEFAULT_MAX_STEPS
    enabled: bool = True
    created_by: Optional[int] = None
    created_at: str = field(default_factory=utcnow)
    last_run_at: Optional[str] = None
    last_status: Optional[str] = None
    last_alert_at: Optional[str] = None
    last_alert_status: Optional[str] = None
    runs_day: Optional[str] = None
    runs_today: int = 0
    history: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "MissionTarget":
        try:
            target_id = str(data["target_id"])
            name = str(data["name"])
            goal = str(data["goal"])
        except (KeyError, TypeError) as exc:
            raise TargetError(f"target is missing a required field: {exc}") from exc
        if not goal.strip():
            raise TargetError("target goal is empty")
        return cls(
            target_id=target_id,
            name=name,
            goal=goal,
            every_minutes=max(1, int(data.get("every_minutes") or DEFAULT_EVERY_MINUTES)),
            max_runs_per_day=max(1, int(data.get("max_runs_per_day") or DEFAULT_MAX_RUNS_PER_DAY)),
            max_steps=max(1, int(data.get("max_steps") or DEFAULT_MAX_STEPS)),
            enabled=bool(data.get("enabled", True)),
            created_by=data.get("created_by"),
            created_at=data.get("created_at") or utcnow(),
            last_run_at=data.get("last_run_at"),
            last_status=data.get("last_status"),
            last_alert_at=data.get("last_alert_at"),
            last_alert_status=data.get("last_alert_status"),
            runs_day=data.get("runs_day"),
            runs_today=int(data.get("runs_today") or 0),
            history=list(data.get("history") or []),
        )

    # -- scheduling -----------------------------------------------------------

    def roll_day(self, now: datetime) -> None:
        today = now.date().isoformat()
        if self.runs_day != today:
            self.runs_day = today
            self.runs_today = 0

    def budget_left(self, now: datetime) -> int:
        self.roll_day(now)
        return max(0, self.max_runs_per_day - self.runs_today)

    def is_due(self, now: datetime) -> bool:
        if not self.enabled or self.budget_left(now) <= 0:
            return False
        last = _parse(self.last_run_at)
        if last is None:
            return True
        return (now - last).total_seconds() >= self.every_minutes * 60

    def record(self, now: datetime, status: str, steps: int, detail: str = "") -> None:
        self.roll_day(now)
        self.runs_today += 1
        self.last_run_at = now.isoformat()
        self.last_status = status
        if status not in FAILED_STATUSES:
            # A run that recovered must alert again the next time it breaks,
            # rather than waiting out the repeat window from the old failure.
            self.last_alert_at = None
            self.last_alert_status = None
        self.history.append({
            "at": self.last_run_at,
            "status": status,
            "steps": steps,
            "detail": detail[:400],
        })
        del self.history[:-20]

    # -- alerting -------------------------------------------------------------

    def needs_alert(self, now: datetime, status: str) -> bool:
        """Should this outcome reach the owner?

        A failure alerts on its first occurrence, when the failure kind changes
        (``needs_attention`` -> ``blocked``), and once per
        ``ALERT_REPEAT_SECONDS`` while it persists. Success never alerts.
        """
        if status not in FAILED_STATUSES:
            return False
        if self.last_alert_at is None or self.last_alert_status != status:
            return True
        last = _parse(self.last_alert_at)
        if last is None:
            return True
        return (now - last).total_seconds() >= ALERT_REPEAT_SECONDS

    def record_alert(self, now: datetime, status: str) -> None:
        self.last_alert_at = now.isoformat()
        self.last_alert_status = status


class TargetStore:
    """A JSON-backed list of standing targets."""

    def __init__(self, path: Optional[str] = None):
        # Read the environment per store, not at import: a test or a second
        # process must be able to point the store somewhere else.
        self.path = path or os.environ.get("GLUTEN_MISSION_TARGETS") or DEFAULT_TARGETS_PATH
        self._lock = threading.RLock()
        self._targets: Dict[str, MissionTarget] = {}
        self._load()

    def _load(self) -> None:
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                raw = json.load(handle)
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            return
        for item in raw.get("targets", []) if isinstance(raw, dict) else []:
            try:
                target = MissionTarget.from_dict(item)
            except (TargetError, TypeError, ValueError):
                continue  # one bad entry must not hide the rest
            self._targets[target.target_id] = target

    def _save(self) -> None:
        directory = os.path.dirname(os.path.abspath(self.path))
        try:
            os.makedirs(directory, exist_ok=True)
            tmp = f"{self.path}.tmp"
            with open(tmp, "w", encoding="utf-8") as handle:
                json.dump({"targets": [t.to_dict() for t in self._targets.values()]},
                          handle, indent=2)
            os.replace(tmp, self.path)
        except OSError:
            # A target store that cannot be written is a degraded state, not a
            # crash: the in-memory view stays usable for this process.
            pass

    def list(self) -> List[MissionTarget]:
        with self._lock:
            return list(self._targets.values())

    def get(self, target_id: str) -> Optional[MissionTarget]:
        with self._lock:
            return self._targets.get(target_id)

    def add(self, name: str, goal: str, *, every_minutes: int = DEFAULT_EVERY_MINUTES,
            max_runs_per_day: int = DEFAULT_MAX_RUNS_PER_DAY,
            max_steps: int = DEFAULT_MAX_STEPS,
            created_by: Optional[int] = None) -> MissionTarget:
        if not (goal or "").strip():
            raise TargetError("goal required")
        if not (name or "").strip():
            raise TargetError("name required")
        target = MissionTarget(
            target_id=f"tgt_{uuid.uuid4().hex[:12]}",
            name=name.strip(),
            goal=goal.strip(),
            every_minutes=max(1, int(every_minutes)),
            max_runs_per_day=max(1, int(max_runs_per_day)),
            max_steps=max(1, int(max_steps)),
            created_by=created_by,
        )
        with self._lock:
            self._targets[target.target_id] = target
            self._save()
        return target

    def remove(self, target_id: str) -> bool:
        with self._lock:
            removed = self._targets.pop(target_id, None) is not None
            if removed:
                self._save()
            return removed

    def save(self) -> None:
        with self._lock:
            self._save()


class MissionScheduler:
    """Runs the targets that are due. Does nothing else."""

    def __init__(self, store: Optional[TargetStore] = None,
                 manager_factory: Optional[Callable[[], Any]] = None,
                 runner_factory: Optional[Callable[[Optional[int]], Any]] = None):
        self.store = store or TargetStore()
        self._manager_factory = manager_factory
        self._runner_factory = runner_factory

    def _manager(self) -> Any:
        if self._manager_factory is not None:
            return self._manager_factory()
        from genesis_protocol.mission.manager import MissionManager

        return MissionManager()

    def _runner(self, user_id: Optional[int]) -> Any:
        if self._runner_factory is not None:
            return self._runner_factory(user_id)
        from genesis_protocol.mission.runner import ToolMissionRunner

        return ToolMissionRunner(
            user_id=user_id,
            owner_approved=True,
            allowed_ops=SCHEDULED_OPERATIONS,
        )

    def tick(self, now: Optional[datetime] = None) -> Dict[str, Any]:
        now = now or _now()
        ran: List[Dict[str, Any]] = []
        skipped: List[Dict[str, Any]] = []
        for target in self.store.list():
            if not target.is_due(now):
                skipped.append({"target_id": target.target_id, "name": target.name,
                                "reason": "not due" if target.enabled else "disabled"})
                continue
            ran.append(self._run_target(target, now))
        self.store.save()
        return {"ran": ran, "skipped": skipped, "at": now.isoformat()}

    def _run_target(self, target: MissionTarget, now: datetime) -> Dict[str, Any]:
        manager = self._manager()
        try:
            mission = manager.create_mission(target.goal, owner_id=target.created_by)
            report = manager.run_mission(
                mission,
                runner=self._runner(target.created_by),
                owner_approved=True,
                max_steps=target.max_steps,
            )
        except Exception as exc:  # a bad target is recorded, never re-raised
            error = f"{type(exc).__name__}: {exc}"
            target.record(now, "error", 0, error)
            return self._result(target, now, "error", 0, error=error)
        status = report.get("status", "unknown")
        steps = int(report.get("steps_used") or 0)
        detail = ", ".join(f"{r['task_id']}={r['status']}" for r in report.get("ran", []))
        target.record(now, status, steps, detail)
        return self._result(
            target, now, status, steps,
            mission_id=report.get("mission_id"),
            ran=report.get("ran", []),
            error=_failure_reason(report),
        )

    def _result(self, target: MissionTarget, now: datetime, status: str,
                steps: int, *, error: str = "", **extra: Any) -> Dict[str, Any]:
        """The tick's record of one run, plus the alert when the owner needs one.

        Deciding *whether* to alert lives here, next to the state that remembers
        it, so the transport (the relay) stays a dumb sender and a second
        transport cannot duplicate or drop alerts on its own.
        """
        result: Dict[str, Any] = {
            "target_id": target.target_id,
            "name": target.name,
            "goal": target.goal[:200],
            "status": status,
            "steps_used": steps,
            "at": now.isoformat(),
        }
        result.update(extra)
        if error:
            result["error"] = error[:300]
        if target.needs_alert(now, status):
            target.record_alert(now, status)
            result["alert"] = {
                "target_id": target.target_id,
                "name": target.name,
                "goal": target.goal[:200],
                "status": status,
                "error": error[:300],
                "at": now.isoformat(),
            }
        return result


__all__ = [
    "MissionTarget",
    "TargetStore",
    "MissionScheduler",
    "TargetError",
    "SCHEDULED_OPERATIONS",
    "FAILED_STATUSES",
    "ALERT_REPEAT_SECONDS",
    "DEFAULT_TARGETS_PATH",
]

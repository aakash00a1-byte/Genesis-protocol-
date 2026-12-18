"""What the background runner is allowed to do when nobody asked.

Every job here is **read-only**: it inspects a subsystem and reports. None of
them merges, deploys, writes a file, changes a setting, or touches a
credential, and a job that names a privileged operation is refused at
registration rather than at run time.

That is the deliberate boundary. "Autonomous" here means the process initiates
work on its own schedule - it does not mean it gains authority it did not have
when a human was driving it.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from genesis_protocol.agentic.policy import PRIVILEGED_OPERATIONS


@dataclass
class WorkItem:
    """One unit of background work."""

    id: str
    kind: str  # "read_only" | "owner_order" | "task_resume"
    goal: str
    operation: str
    payload: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "goal": self.goal,
            "operation": self.operation,
            "payload": self.payload,
        }


class PrivilegedJobRefused(ValueError):
    """A job tried to name an operation the agent may never perform itself."""


def _diagnostics_scan() -> Dict[str, Any]:
    from genesis_protocol.diagnostics import Diagnostics

    report = Diagnostics().run()
    return {
        "healthy": report.healthy,
        "subsystems": [
            {"name": r.name, "status": r.status, "detail": r.detail} for r in report.results
        ],
    }


def _guardian_monitor() -> Dict[str, Any]:
    from genesis_protocol.guardian.guardian import Guardian

    data = Guardian().monitor().to_dict()
    return {
        "read_only": data["read_only"],
        "findings": data["finding_count"],
        "actions_taken": data["actions_taken"],
        "severity": data["highest_severity"],
    }


def _gate_status() -> Dict[str, Any]:
    from genesis_protocol.bounded.autonomy import get_bounded_autonomy

    return get_bounded_autonomy().status()


def _recovery_status() -> Dict[str, Any]:
    from genesis_protocol.recovery import RecoveryManager

    return RecoveryManager().status()


READ_ONLY_JOBS: Dict[str, Callable[[], Dict[str, Any]]] = {
    "diagnostics_scan": _diagnostics_scan,
    "guardian_monitor": _guardian_monitor,
    "gate_status": _gate_status,
    "recovery_status": _recovery_status,
}


class ReadOnlyWorkSource:
    """Hands out the read-only jobs in a stable rotation.

    A job is refused at construction if it declares a privileged operation, so
    a later edit to the catalog cannot quietly give the runner authority.
    """

    def __init__(self, jobs: Optional[List[WorkItem]] = None):
        if jobs is None:
            jobs = [
                WorkItem(id=name, kind="read_only", goal=f"run {name}",
                         operation="read", payload={})
                for name in READ_ONLY_JOBS
            ]
        for job in jobs:
            if job.operation in PRIVILEGED_OPERATIONS:
                raise PrivilegedJobRefused(
                    f"job '{job.id}' declares privileged operation '{job.operation}'"
                )
        self._jobs = jobs
        self._cursor = 0

    @property
    def jobs(self) -> List[WorkItem]:
        return list(self._jobs)

    def next(self) -> Optional[WorkItem]:
        if not self._jobs:
            return None
        job = self._jobs[self._cursor % len(self._jobs)]
        self._cursor += 1
        return job

    def execute(self, item: WorkItem) -> Dict[str, Any]:
        job = READ_ONLY_JOBS.get(item.id)
        if job is None:
            return {"success": False, "error": f"unknown job '{item.id}'"}
        try:
            return {"success": True, **job()}
        except Exception as exc:  # a broken probe is reported, never hidden
            return {"success": False, "error": f"{type(exc).__name__}: {exc}"}

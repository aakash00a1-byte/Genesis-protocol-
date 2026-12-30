"""Continuous background work, bounded and owner-controllable.

This is the piece that was deliberately missing: nothing in the app woke itself
up. The runner adds that, without widening authority:

* Every tick passes the P8 gate (kill switch, resource governor, rate limit,
  runaway guard, budget) before anything runs. A refusal is free and recorded.
* The work it self-initiates is read-only (``work.ReadOnlyWorkSource``): it
  inspects subsystems and reports. It never merges, deploys, writes a setting
  or touches a credential - those stay behind ``AgentPolicy`` and an owner.
* A tick that keeps failing halts the runner instead of spinning. Restarting
  after a halt needs an owner.
* Every tick is journalled, and the status is written to disk, so the answer to
  "what has it been doing?" is evidence, not a claim.
"""
from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Optional

from genesis_protocol.agentic.audit import AuditLog, get_audit_log
from genesis_protocol.background.work import ReadOnlyWorkSource, WorkItem


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


DEFAULT_INTERVAL_S = 300.0
# Per rolling window, not per lifetime: a process-lifetime scope that never
# refills its budget would be permanently exhausted 15 minutes after boot.
BACKGROUND_WINDOW_S = 900.0
# The wall-clock ceiling has to sit strictly inside the window. Elapsed time is
# measured from the window start, and the window rolls on wall time, so a
# ceiling equal to the window resets the clock at the very moment it is reached
# and can never trip - the guard would be dead code in production.
BACKGROUND_WALL_S = BACKGROUND_WINDOW_S - 60.0
MIN_INTERVAL_S = 15.0
DEFAULT_MAX_CONSECUTIVE_FAILURES = 3


@dataclass
class RunnerStatus:
    running: bool = False
    halted: bool = False
    halt_reason: str = ""
    interval_s: float = DEFAULT_INTERVAL_S
    ticks: int = 0
    allowed: int = 0
    refused: int = 0
    failed: int = 0
    idle: int = 0
    consecutive_failures: int = 0
    started_at: Optional[str] = None
    last_tick_at: Optional[str] = None
    last_action: Optional[str] = None
    last_reason: str = ""
    last_result: Dict[str, Any] = field(default_factory=dict)
    last_dispatch: Dict[str, Any] = field(default_factory=dict)
    last_collaboration: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class BackgroundRunner:
    """One bounded loop that initiates read-only work on a schedule."""

    def __init__(
        self,
        interval_s: float = DEFAULT_INTERVAL_S,
        gate: Optional[Any] = None,
        kill_switch: Optional[Any] = None,
        source: Optional[Any] = None,
        audit: Optional[AuditLog] = None,
        store_path: Optional[str] = None,
        max_consecutive_failures: int = DEFAULT_MAX_CONSECUTIVE_FAILURES,
        executor: Optional[Callable[[WorkItem], Dict[str, Any]]] = None,
        dispatcher: Optional[Any] = None,
        observer: Optional[Callable[[Dict[str, Any]], None]] = None,
        collaboration_worker: Optional[Any] = None,
    ):
        self.interval_s = max(MIN_INTERVAL_S, float(interval_s))
        self._gate = gate
        self._kill_switch = kill_switch
        self.source = source if source is not None else ReadOnlyWorkSource()
        self.audit = audit or get_audit_log()
        self.store_path = store_path
        self.max_consecutive_failures = max(1, int(max_consecutive_failures))
        self._executor = executor
        self.dispatcher = dispatcher
        # Called after a successful tick; a mirror hook must never break the loop.
        self.observer: Optional[Callable[[Dict[str, Any]], None]] = observer
        self.collaboration_worker = collaboration_worker

        self.status_data = RunnerStatus(interval_s=self.interval_s)
        self._stop_event = threading.Event()
        self._tick_lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        # Reentrant: the early-return paths in start()/stop() report status()
        # while still holding this lock, and status() reads it too.
        self._status_lock = threading.RLock()
        self._configure_budget()

    def _configure_budget(self) -> None:
        """Give the background scope a refilling budget of its own."""
        from genesis_protocol.bounded.budget import BudgetLimits

        budgets = getattr(self.gate, "budgets", None)
        if budgets is None:
            return
        try:
            budgets.configure("background", BudgetLimits(
                cost_usd=0.05, tokens=5_000, requests=20, tool_calls=10,
                wall_seconds=BACKGROUND_WALL_S, window_seconds=BACKGROUND_WINDOW_S,
            ))
        except Exception:
            pass

    # -- lazily resolved collaborators -------------------------------------
    @property
    def gate(self) -> Any:
        if self._gate is None:
            from genesis_protocol.bounded.autonomy import get_bounded_autonomy

            self._gate = get_bounded_autonomy()
        return self._gate

    @property
    def kill_switch(self) -> Any:
        if self._kill_switch is None:
            from genesis_protocol.guardian.killswitch import get_kill_switch

            self._kill_switch = get_kill_switch()
        return self._kill_switch

    # -- lifecycle ---------------------------------------------------------
    def start(self, owner_approved: bool = False) -> Dict[str, Any]:
        """Start the loop. A halted runner needs an owner to restart it."""
        with self._status_lock:
            if self._thread is not None and self._thread.is_alive():
                return {"started": False, "reason": "already running", **self.status()}
            if self.status_data.halted and not owner_approved:
                return {
                    "started": False,
                    "reason": f"halted ({self.status_data.halt_reason}); owner approval required",
                    **self.status(),
                }
            self.status_data.halted = False
            self.status_data.halt_reason = ""
            self.status_data.consecutive_failures = 0
            self.status_data.running = True
            self.status_data.started_at = _utcnow()
            self._stop_event = threading.Event()
            thread = threading.Thread(
                target=self._loop, name="genesis-background", daemon=True
            )
            self._thread = thread
        self._journal("background_started", allowed=True, reason="start")
        thread.start()
        return {"started": True, **self.status()}

    def stop(self, owner_approved: bool = False, reason: str = "stopped") -> Dict[str, Any]:
        """Stop the loop promptly; the sleeping interval is interrupted."""
        with self._status_lock:
            if not owner_approved and self.status_data.halted is False and self._thread is None:
                # Nothing to stop, but say so instead of pretending.
                return {"stopped": False, "reason": "not running", **self.status()}
            self._stop_event.set()
            thread = self._thread
            self._thread = None
            self.status_data.running = False
        if thread is not None and thread.is_alive():
            thread.join(timeout=5.0)
        self._journal("background_stopped", allowed=True, reason=reason)
        return {"stopped": True, "reason": reason, **self.status()}

    def _loop(self) -> None:
        stop_event = self._stop_event
        while not stop_event.is_set():
            try:
                self.tick()
            except Exception as exc:  # a tick must never kill the thread silently
                self._record_failure(f"{type(exc).__name__}: {exc}")
            if self.status_data.halted:
                break
            stop_event.wait(self.interval_s)
        with self._status_lock:
            self.status_data.running = False

    # -- one iteration -----------------------------------------------------
    def tick(self) -> Dict[str, Any]:
        """Run at most one work item. Refuses rather than overlapping."""
        if not self._tick_lock.acquire(blocking=False):
            return {"skipped": True, "reason": "a tick is already running", **self.status()}
        try:
            return self._tick()
        finally:
            self._tick_lock.release()

    def _tick(self) -> Dict[str, Any]:
        with self._status_lock:
            self.status_data.ticks += 1
            self.status_data.last_tick_at = _utcnow()

        # 1. emergency stop, checked before anything else.
        try:
            engaged = self.kill_switch.is_engaged()
        except Exception:
            engaged = True
        if engaged is not False:
            return self._refuse("kill switch engaged")

        item = self.source.next()
        if item is None:
            with self._status_lock:
                self.status_data.idle += 1
            # Collaboration is an independent inbox poll. It must still run
            # on idle maintenance ticks; otherwise an empty diagnostics queue
            # silently starves every registered OpenHands conversation.
            self._collaborate()
            return self._save({"ok": True, "idle": True, "reason": "no work"})

        # 2. the bounded gate decides whether this action may run at all.
        #    The probes are the system's own maintenance checks, so they are
        #    "standard" work: allowed in normal/reduced, refused in minimal and
        #    halted. "optional" would mean a container sitting at 82% disk never
        #    checks itself, which is the opposite of what a self-monitor is for.
        decision = self.gate.authorize(
            scope="background", action=item.id, work="standard"
        )
        allowed = getattr(decision, "allowed", False)
        reason = getattr(decision, "reason", "")
        if not allowed:
            return self._refuse(reason or "gate refused", action=item.id)

        # 3. run it.
        try:
            result = self._execute(item)
            ok = bool(result.get("success"))
        except Exception as exc:
            result = {"success": False, "error": f"{type(exc).__name__}: {exc}"}
            ok = False

        with self._status_lock:
            self.status_data.allowed += 1
            self.status_data.last_action = item.id
            self.status_data.last_reason = "ok" if ok else result.get("error", "failed")
            # Keep the job's own numbers, not just success: "ok" with no detail
            # cannot be checked, and a memory job that wrote nothing looked
            # identical to one that wrote ten.
            scalar = (str, int, float, bool, type(None))
            self.status_data.last_result = {
                k: v for k, v in list(result.items())[:10] if isinstance(v, scalar)
            }
        self._journal("background_tick", allowed=True, reason=item.id, detail={
            "kind": item.kind, "success": ok,
        })
        if ok:
            with self._status_lock:
                self.status_data.consecutive_failures = 0
            self._notify(result)
            self._collaborate()
            self._dispatch()
        else:
            self._record_failure(result.get("error", "job failed"))
        return self._save({"ok": ok, "action": item.id, "result": result})

    def _notify(self, result: Dict[str, Any]) -> None:
        """Tell the observer a tick succeeded. Its failure is recorded, not raised."""
        if self.observer is None:
            return
        try:
            self.observer(result)
        except Exception as exc:  # noqa: BLE001
            self._journal("background_observer_failed", allowed=False,
                          reason=f"{type(exc).__name__}: {exc}")

    def _collaborate(self) -> None:
        """Run one quota-bounded OpenHands collaboration tick when explicitly enabled."""
        if self.collaboration_worker is None:
            return
        try:
            decision = self.gate.authorize(
                scope="background",
                action="openhands_collaboration",
                work="optional",
            )
            if not getattr(decision, "allowed", False):
                outcome = {"ran": False, "reason": getattr(decision, "reason", "gate refused")}
            else:
                outcome = {"ran": True, **self.collaboration_worker.tick()}
        except Exception as exc:
            outcome = {"ran": False, "reason": type(exc).__name__}
        with self._status_lock:
            self.status_data.last_collaboration = outcome
        self._journal(
            "background_openhands_collaboration",
            allowed=bool(outcome.get("ran") and outcome.get("ok", False)),
            reason=str(outcome.get("reason", "")),
            detail={"sessions_checked": outcome.get("sessions_checked", 0)},
        )

    def _dispatch(self) -> None:
        """Spend one allowed tick on handing the agent one bounded order.

        Only a tick that actually ran may dispatch, so a refusal stays free and
        a halted runner cannot keep queueing work. The dispatcher owns every
        guardrail and can only refuse, so a failure here is reported in the
        status rather than counted against the runner.
        """
        if self.dispatcher is None:
            return
        try:
            outcome = self.dispatcher.maybe_dispatch()
        except Exception as exc:
            outcome = {"dispatched": False, "reason": f"{type(exc).__name__}"}
        with self._status_lock:
            self.status_data.last_dispatch = outcome
        if outcome.get("dispatched"):
            self._journal("background_dispatched", allowed=True,
                          reason=str(outcome.get("id", "")),
                          detail={"instruction": outcome.get("instruction", "")})

    def _execute(self, item: WorkItem) -> Dict[str, Any]:
        if self._executor is not None:
            return self._executor(item)
        return self.source.execute(item)

    def _refuse(self, reason: str, action: str = "tick") -> Dict[str, Any]:
        # A refusal that does not say which resource blocked it cannot be acted
        # on, so the governor's own reasons travel with it.
        governor = None
        try:
            gov = getattr(self.gate, "governor", None)
            if gov is not None:
                governor = gov.evaluate().to_dict()
        except Exception:
            governor = None
        with self._status_lock:
            self.status_data.refused += 1
            self.status_data.last_action = action
            self.status_data.last_reason = reason
            self.status_data.last_result = {"refused": True, "reason": reason,
                                            "governor": governor}
        self._journal("background_refused", allowed=False, reason=reason,
                      detail={"action": action, "governor": governor})
        return self._save({"ok": False, "refused": True, "reason": reason, "governor": governor})

    def _record_failure(self, error: str) -> None:
        with self._status_lock:
            self.status_data.failed += 1
            self.status_data.consecutive_failures += 1
            failures = self.status_data.consecutive_failures
            halt = failures >= self.max_consecutive_failures
            if halt:
                self.status_data.halted = True
                self.status_data.halt_reason = (
                    f"{failures} consecutive failures; last: {error}"
                )
        if halt:
            self._journal("background_halted", allowed=False, reason=error)
            self._stop_event.set()

    def _journal(self, event: str, allowed: bool, reason: str = "", detail: Any = None) -> None:
        try:
            self.audit.record(event, user_id=None, tool="background_runner",
                              allowed=allowed, reason=reason, detail=detail)
        except Exception:
            pass

    # -- reporting ---------------------------------------------------------
    def status(self) -> Dict[str, Any]:
        with self._status_lock:
            data = self.status_data.to_dict()
            data["thread_alive"] = bool(self._thread is not None and self._thread.is_alive())
            data["work_kinds"] = sorted({item.kind for item in getattr(self.source, "jobs", [])})
            data["store_path"] = self.store_path
            if self.dispatcher is not None:
                try:
                    data["dispatch"] = self.dispatcher.status()
                except Exception:
                    data["dispatch"] = {"enabled": None}
        return data

    def _save(self, outcome: Dict[str, Any]) -> Dict[str, Any]:
        status = self.status()
        if self.store_path:
            try:
                os.makedirs(os.path.dirname(self.store_path) or ".", exist_ok=True)
                tmp = f"{self.store_path}.tmp"
                with open(tmp, "w") as fh:
                    json.dump(status, fh)
                os.replace(tmp, self.store_path)
            except Exception:
                pass
        return {**outcome, "status": status}


_runner: Optional[BackgroundRunner] = None
_runner_lock = threading.Lock()


def get_background_runner() -> BackgroundRunner:
    """The process-wide runner, configured from the environment."""
    global _runner
    with _runner_lock:
        if _runner is None:
            # One interval source, and the work loop's own setting wins.
            from genesis_protocol.background.service import interval_s as work_interval

            interval = work_interval()
            failures = int(os.getenv("GLUTEN_BACKGROUND_MAX_FAILURES", DEFAULT_MAX_CONSECUTIVE_FAILURES))
            store = os.getenv(
                "GLUTEN_BACKGROUND_STATUS_FILE",
                os.path.join("data", "gluten_background.json"),
            )
            from genesis_protocol.background.jobs import GenesisWorkSource

            _runner = BackgroundRunner(
                interval_s=interval,
                store_path=store,
                max_consecutive_failures=failures,
                source=GenesisWorkSource(),
                dispatcher=_build_dispatcher(),
                observer=_build_observer(),
                collaboration_worker=_build_collaboration_worker(),
            )
        return _runner


def _build_collaboration_worker() -> Optional[Any]:
    """Keep collaboration off unless the operator explicitly enables it."""
    enabled = os.getenv("GLUTEN_OPENHANDS_COLLABORATION", "0").strip().lower()
    if enabled not in {"1", "2", "true", "yes", "on"}:
        return None
    if not os.getenv("OPENHANDS_API_KEY", "").strip():
        return None
    try:
        from genesis_protocol.integrations.openhands_conversation import OpenHandsCollaborationWorker

        return OpenHandsCollaborationWorker(
            max_sessions=int(os.getenv("GLUTEN_OPENHANDS_MAX_SESSIONS", "2")),
            max_events_per_session=1,
        )
    except Exception:
        return None


def _build_observer() -> Optional[Callable[[Dict[str, Any]], None]]:
    """Mirror state after progress. Off with GLUTEN_PROGRESS_MIRROR=0."""
    if os.getenv("GLUTEN_PROGRESS_MIRROR", "1").strip() in ("0", "false", "False"):
        return None
    try:
        from genesis_protocol.background.progress_mirror import get_progress_mirror

        return get_progress_mirror()
    except Exception:  # noqa: BLE001 - a missing mirror must not stop the loop
        return None


def _build_dispatcher() -> Optional[Any]:
    """The work-order dispatcher, configured from the environment."""
    from genesis_protocol.background.dispatch import (
        DEFAULT_QUEUE_FILE, DispatchPolicy, WorkOrderDispatcher,
    )

    queue = os.getenv("GLUTEN_DISPATCH_QUEUE_FILE") or os.path.join(
        os.getenv("TELEGRAM_QUEUE_DIR", "/tmp").strip() or "/tmp",
        os.path.basename(DEFAULT_QUEUE_FILE),
    )
    policy = DispatchPolicy(
        enabled=dispatch_enabled(),
        min_interval_s=float(os.getenv("GLUTEN_DISPATCH_MIN_INTERVAL_S", "3600")),
        daily_cap=int(os.getenv("GLUTEN_DISPATCH_DAILY_CAP", "8")),
    )
    return WorkOrderDispatcher(
        queue_path=queue,
        policy=policy,
        store_path=os.getenv("GLUTEN_DISPATCH_LEDGER", os.path.join("data", "gluten_dispatch.json")),
        audit=get_audit_log(),
    )


def dispatch_enabled() -> bool:
    return os.getenv("GLUTEN_BACKGROUND_DISPATCH", "0").strip().lower() in {"1", "true", "yes", "on"}


def background_enabled() -> bool:
    """One switch, two names: GLUTEN_WORK_LOOP wins, the old name still counts."""
    from genesis_protocol.background.service import enabled

    return enabled()


def autostart() -> Dict[str, Any]:
    """Start the runner when the deployment asked for it, and say what happened."""
    if not background_enabled():
        return {"started": False,
                "reason": "GLUTEN_WORK_LOOP=0 (or GLUTEN_BACKGROUND_AUTONOMY=0): the loop is parked"}
    return get_background_runner().start(owner_approved=True)

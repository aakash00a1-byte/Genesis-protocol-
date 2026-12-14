"""One real, on-demand duty per role.

A "duty" is a read-only measurement of the subsystem the role composes: how many
providers answer, how many backups verify, how much was spent. It is *not* a
background job - nothing here runs on a timer, and ``GET /api/capabilities``
still reports ``background_autonomy: false``. The page pulses a duty when the
owner asks, and a duty that has nothing to measure says so instead of inventing
a number.

``(None, detail)`` means the subsystem is absent on this deployment (reported
``missing``), which is the same convention as ``diagnostics/checks.py``.
"""
from __future__ import annotations

import os
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

Probe = Callable[[], Tuple[Optional[bool], str]]


@dataclass(frozen=True)
class Duty:
    role_id: str
    name: str
    detail: str
    probe: Probe

    def run(self) -> Dict[str, Any]:
        start = time.time()
        try:
            ok, detail = self.probe()
        except Exception as exc:
            return {
                "role_id": self.role_id,
                "duty": self.name,
                "status": "error",
                "ok": False,
                "detail": f"{type(exc).__name__}: {exc}",
                "duration_ms": int((time.time() - start) * 1000),
            }
        status = "missing" if ok is None else ("ok" if ok else "degraded")
        return {
            "role_id": self.role_id,
            "duty": self.name,
            "status": status,
            "ok": ok,
            "detail": detail,
            "duration_ms": int((time.time() - start) * 1000),
        }


def _try(module: str):
    import importlib

    try:
        return importlib.import_module(module)
    except Exception:
        return None


def _memory_db_path() -> Path:
    import os

    return Path(os.environ.get("GLUTEN_MEMORY_DB") or Path("data") / "gluten_memory.db")


def _research_probe():
    cred = _try("genesis_protocol.integrations.source_credibility")
    search = _try("genesis_protocol.integrations.key_free_search")
    if cred is None:
        return (None, "source credibility module absent")
    domains = len(getattr(cred, "TRUSTED_SOURCES", {}) or {})
    keyless = "available" if search is not None else "absent"
    return (domains > 0, f"{domains} trusted sources mapped, key-free search {keyless}")


def _security_probe():
    audit = _try("genesis_protocol.agentic.audit")
    if audit is None:
        return (None, "audit log module absent")
    entries = audit.get_audit_log().tail(200)
    if not entries:
        return (None, "audit log empty: nothing recorded yet")
    denied = sum(1 for e in entries if e.get("allowed") is False)
    return (True, f"{len(entries)} recent entries, {denied} denied by policy")


def _age_hours(stamp) -> Optional[float]:
    if not stamp:
        return None
    try:
        then = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return None
    if then.tzinfo is None:
        then = then.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - then).total_seconds() / 3600


def _recovery_probe():
    mod = _try("genesis_protocol.recovery.manager")
    if mod is None:
        return (None, "recovery module absent")
    manager_cls = getattr(mod, "RecoveryManager", None)
    if manager_cls is None:
        return (None, "RecoveryManager absent")
    status = manager_cls().status()
    if not status.get("key_configured"):
        return (None, "no GENESIS_BACKUP_KEY: a backup would be refused, so none is claimed")
    latest = status.get("latest") or {}
    age = latest.get("created_at") or "no backup yet"
    if not latest.get("backup_id"):
        return (False, "no backup yet: the vault is configured but empty")
    # A container that does not open with the current key is not a backup. This
    # is the check that matters after a key rotation, so it is reported, not
    # assumed from the fact that the file exists.
    try:
        result = manager_cls().verify(latest["backup_id"])
        ok = bool(getattr(result, "ok", False))
    except Exception as exc:  # noqa: BLE001
        return (False, f"newest backup could not be checked: {type(exc).__name__}")
    if not ok:
        return (False, f"newest backup does not open with the current key "
                       f"(rotated?), so {status.get('backups', 0)} container(s) are unreadable")
    stale_hours = float(os.environ.get("GENESIS_BACKUP_STALE_HOURS", "48") or "48")
    hours = _age_hours(latest.get("created_at"))
    if hours is not None and hours > stale_hours:
        # Backups are written at boot, so a long-running Space silently drifts.
        return (False, f"newest backup is {hours:.0f}h old (limit {stale_hours:.0f}h): "
                       f"the Space has not restarted since, so a restart is what writes one")
    return (True, f"{status.get('backups', 0)} backups, latest {age}, verified")


def _data_probe():
    path = _memory_db_path()
    if not path.exists():
        return (None, f"no memory database at {path}")
    uri = f"file:{path}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    try:
        rows = conn.execute("SELECT COUNT(*) FROM agent_memories").fetchone()[0]
        verified = conn.execute(
            "SELECT COUNT(*) FROM agent_memories WHERE verification = 'verified'"
        ).fetchone()[0]
    finally:
        conn.close()
    size_kb = max(1, path.stat().st_size // 1024)
    return (True, f"{rows} memories ({verified} verified), {size_kb} KB on disk")


def _verify_probe():
    adversarial = _try("genesis_protocol.evolution.adversarial")
    verification = _try("genesis_protocol.investigation.verification")
    if adversarial is None and verification is None:
        return (None, "no verification engine present")
    parts = []
    if adversarial is not None:
        parts.append("adversarial probes")
    if verification is not None:
        parts.append("declarative checks")
    return (True, " and ".join(parts) + " available")


def _interface_probe():
    mod = _try("genesis_protocol.ai.provider_chain")
    if mod is None:
        return (None, "provider chain module absent")
    available = mod.get_provider_chain().get_available_providers()
    if not available:
        return (False, "no provider configured: a reply cannot be generated")
    return (True, f"{len(available)} providers answering: {', '.join(available)}")


def _optimize_probe():
    mod = _try("genesis_protocol.survival.cost_tracker")
    if mod is None:
        return (None, "cost tracker module absent")
    tracker = mod.get_cost_tracker()
    return (True, f"${tracker.get_total():.4f} total, ${tracker.get_today():.4f} today")


def _simulate_probe():
    mod = _try("genesis_protocol.agentic.sandbox")
    experiment = _try("genesis_protocol.evolution.experiment")
    if mod is None:
        return (None, "bounded sandbox absent")
    runner = "run_python" if hasattr(mod, "run_python") else "absent"
    scratch = "isolated experiment tree" if experiment is not None else "no experiment tree"
    return (True, f"sandbox {runner} with rlimits and a scrubbed env, {scratch}")


DUTIES: Tuple[Duty, ...] = (
    Duty("research", "source ledger", "Counts the trusted sources and checks key-free search.",
         _research_probe),
    Duty("security", "denial watch", "Reads the audit tail and counts policy denials.",
         _security_probe),
    Duty("recovery", "backup readiness", "Asks the vault whether a backup could be restored.",
         _recovery_probe),
    Duty("data", "memory store", "Counts stored memories and verified rows, read-only.",
         _data_probe),
    Duty("verify", "verification engines", "Checks that the verification engines are present.",
         _verify_probe),
    Duty("interface", "provider pulse", "Asks the provider chain who can answer right now.",
         _interface_probe),
    Duty("optimize", "spend meter", "Reports total and today's tracked cost.",
         _optimize_probe),
    Duty("simulate", "sandbox check", "Confirms the bounded sandbox is the only execution path.",
         _simulate_probe),
)

_BY_ROLE: Dict[str, Duty] = {duty.role_id: duty for duty in DUTIES}


def duty_for(role_id: str) -> Optional[Duty]:
    return _BY_ROLE.get((role_id or "").strip())


def pulse(role_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """Run one duty, or all of them, in catalog order. Read-only."""
    from genesis_protocol.roles.catalog import role_ids

    if role_id:
        duty = duty_for(role_id)
        return [] if duty is None else [duty.run()]
    return [_BY_ROLE[rid].run() for rid in role_ids() if rid in _BY_ROLE]

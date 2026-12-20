"""Turn one allowed background tick into one work order for the agent.

The runner may only start work it can do itself: read-only probes. The work
that needs a real agent (fix a model name, verify a live feed, repair a failing
test) happens outside this process, on the OpenHands harness, and lands as a
pull request the owner approves. So the useful thing an allowed tick can do is
*dispatch*: park one instruction on the task queue that ``/do`` already uses.

That keeps the expensive work off the Space, which matters because the Space is
the constrained box (memory/disk), not the runner. It also keeps authority
unchanged: an order only opens a PR, and nothing merges without ``/approve``.

Every guardrail here can only refuse. Dispatch is off unless explicitly enabled,
and it is skipped when an order is already pending, when the cooldown has not
elapsed, when the daily cap is reached, or when every instruction was used
recently.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Sequence

DEFAULT_QUEUE_FILE = "/tmp/telegram_task_queue.json"
QUEUE_MAX = 200
PENDING_STATES = {"queued", "running"}

# Every instruction must be bounded, verifiable and must leave the controls
# alone: a dispatched order that edits the gate could weaken its own review.
_PROTECTED = (
    "Do not touch .github/, scripts/self_improve.py, scripts/patch_verification.py, "
    "scripts/hf_deploy.sh, or genesis_protocol/updates/."
)
_NO_WORK = 'If nothing is broken, change no code and reply "nothing to fix".'

DEFAULT_INSTRUCTIONS: Sequence[str] = (
    # 1. model names rot; a retired name answers 404/410 and reads like a bad key
    "Verify the model catalog in genesis_protocol/ai/scoring_engine.py against the vendors' "
    "own APIs. For each model in MODEL_CATALOG call the vendor's models endpoint with the "
    "configured key, then make one real test call and keep only the models that answer with "
    "content. Remove or replace the rest, take context windows from the API (never from a "
    "headline), update INTENT_WEIGHTS to match, and add a test for every change. "
    f"{_PROTECTED} {_NO_WORK}",
    # 2. the key-free live tools are the only reason chat can answer "aaj ka mausam"
    "Probe the key-free live-data tools end to end: get_weather, get_exchange_rate, "
    "get_crypto_price and web_search. Each must return real data from its provider "
    "(wttr.in, api.frankfurter.app, CoinGecko/Coinbase, DuckDuckGo/Google News RSS) on "
    "{date}. For anything that fails, fix the provider or its fallback and add a test that "
    "would have caught it. Never replace a failure with an invented number. "
    f"{_PROTECTED} {_NO_WORK}",
    # 3. the repo's own answer to "is anything broken?"
    "Run `python3 scripts/health_check.py --no-send` and then the full test suite. Fix the "
    "single most important real failure - the one with the largest blast radius - and nothing "
    "else. Add or update one test that would have caught it. "
    f"{_PROTECTED} {_NO_WORK}",
    # 4. the owner's own idea: read today's launches, apply only what is verified
    "Read today's AI launches from Google News RSS. Pick at most ONE model that is free-tier "
    "usable AND verified with a real test call, then wire it into the model catalog with a "
    "test. Do not switch any default. "
    f"{_PROTECTED} {_NO_WORK}",
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _fingerprint(instruction: str) -> str:
    return hashlib.sha256(instruction.encode("utf-8")).hexdigest()[:16]


@dataclass
class DispatchPolicy:
    """Limits on how often an allowed tick may spend an agent conversation."""

    enabled: bool = False
    min_interval_s: float = 3600.0
    daily_cap: int = 8
    dedupe_window_s: float = 86400.0
    instructions: Sequence[str] = field(default_factory=lambda: DEFAULT_INSTRUCTIONS)


class WorkOrderDispatcher:
    """Parks at most one work order, and only when every guardrail allows it."""

    def __init__(
        self,
        queue_path: str = DEFAULT_QUEUE_FILE,
        policy: Optional[DispatchPolicy] = None,
        store_path: Optional[str] = None,
        clock: Optional[Callable[[], datetime]] = None,
        audit: Optional[Any] = None,
    ):
        self.queue_path = queue_path
        self.policy = policy or DispatchPolicy()
        self.store_path = store_path
        self._clock = clock or _utcnow
        self._audit = audit
        self._state: Optional[Dict[str, Any]] = None

    # -- state -------------------------------------------------------------
    def _load_state(self) -> Dict[str, Any]:
        if self._state is not None:
            return self._state
        state: Dict[str, Any] = {"dispatched": []}
        if self.store_path:
            try:
                with open(self.store_path) as fh:
                    loaded = json.load(fh)
                if isinstance(loaded, dict) and isinstance(loaded.get("dispatched"), list):
                    state = loaded
            except FileNotFoundError:
                pass
            except Exception:
                # An unreadable ledger must not become an unlimited one.
                state = {"dispatched": [], "unreadable": True}
        self._state = state
        return state

    def _save_state(self) -> None:
        if not self.store_path or self._state is None:
            return
        try:
            os.makedirs(os.path.dirname(self.store_path) or ".", exist_ok=True)
            tmp = f"{self.store_path}.tmp"
            with open(tmp, "w") as fh:
                json.dump(self._state, fh)
            os.replace(tmp, self.store_path)
        except Exception:
            pass

    # -- queue -------------------------------------------------------------
    def _read_queue(self) -> Optional[List[Dict[str, Any]]]:
        try:
            with open(self.queue_path) as fh:
                data = json.load(fh)
        except FileNotFoundError:
            return []
        except Exception:
            return None
        return data if isinstance(data, list) else None

    def _append_order(self, instruction: str) -> str:
        queue = self._read_queue() or []
        order_id = f"{int(time.time() * 1000) % 100000000}"
        queue.append({
            "id": order_id,
            "instruction": instruction[:2000],
            "state": "queued",
            "pr": "",
            "note": "dispatched by the background runner",
            "created": self._clock().strftime("%Y-%m-%dT%H:%M:%SZ"),
        })
        os.makedirs(os.path.dirname(self.queue_path) or ".", exist_ok=True)
        tmp = f"{self.queue_path}.tmp"
        with open(tmp, "w") as fh:
            json.dump(queue[-QUEUE_MAX:], fh)
        os.replace(tmp, self.queue_path)
        return order_id

    # -- decision ----------------------------------------------------------
    def maybe_dispatch(self) -> Dict[str, Any]:
        """Dispatch one order, or explain why not. Never raises."""
        try:
            return self._maybe_dispatch()
        except Exception as exc:
            return {"dispatched": False, "reason": f"dispatch error: {type(exc).__name__}"}

    def _maybe_dispatch(self) -> Dict[str, Any]:
        policy = self.policy
        if not policy.enabled:
            return {"dispatched": False, "reason": "dispatch disabled"}

        queue = self._read_queue()
        if queue is None:
            return {"dispatched": False, "reason": "task queue unreadable"}
        pending = [o for o in queue if isinstance(o, dict) and o.get("state") in PENDING_STATES]
        if pending:
            return {"dispatched": False, "reason": f"{len(pending)} order(s) already pending"}

        now = self._clock()
        state = self._load_state()
        if state.get("unreadable"):
            return {"dispatched": False, "reason": "dispatch ledger unreadable"}

        history = [h for h in state.get("dispatched", []) if isinstance(h, dict) and h.get("at")]
        parsed: List[tuple] = []
        for entry in history:
            try:
                parsed.append((datetime.fromisoformat(entry["at"]), entry))
            except Exception:
                continue

        if parsed:
            last_at = max(p[0] for p in parsed)
            elapsed = (now - last_at).total_seconds()
            if elapsed < policy.min_interval_s:
                return {
                    "dispatched": False,
                    "reason": f"cooldown ({int(elapsed)}s of {int(policy.min_interval_s)}s)",
                }

        today = now.date()
        used_today = sum(1 for at, _ in parsed if at.date() == today)
        if used_today >= policy.daily_cap:
            return {"dispatched": False, "reason": f"daily cap reached ({used_today})"}

        recent = {
            entry.get("fingerprint")
            for at, entry in parsed
            if (now - at).total_seconds() < policy.dedupe_window_s
        }
        instruction = None
        for candidate in policy.instructions:
            text = candidate.replace("{date}", today.isoformat())
            if _fingerprint(text) not in recent:
                instruction = text
                break
        if instruction is None:
            return {"dispatched": False, "reason": "every instruction was dispatched recently"}

        order_id = self._append_order(instruction)
        state.setdefault("dispatched", []).append({
            "at": now.isoformat(),
            "id": order_id,
            "fingerprint": _fingerprint(instruction),
            "instruction": instruction[:120],
        })
        state["dispatched"] = state["dispatched"][-200:]
        self._save_state()
        self._record(order_id, instruction)
        return {
            "dispatched": True,
            "reason": "ok",
            "id": order_id,
            "instruction": instruction[:120],
            "used_today": used_today + 1,
        }

    def _record(self, order_id: str, instruction: str) -> None:
        if self._audit is None:
            return
        try:
            self._audit.record(
                "background_dispatch", user_id=None, tool="background_runner",
                allowed=True, reason=order_id, detail={"instruction": instruction[:120]},
            )
        except Exception:
            pass

    def status(self) -> Dict[str, Any]:
        state = self._load_state()
        history = [h for h in state.get("dispatched", []) if isinstance(h, dict)]
        return {
            "enabled": self.policy.enabled,
            "queue_path": self.queue_path,
            "min_interval_s": self.policy.min_interval_s,
            "daily_cap": self.policy.daily_cap,
            "dispatched_total": len(history),
            "last_dispatch": history[-1] if history else None,
        }

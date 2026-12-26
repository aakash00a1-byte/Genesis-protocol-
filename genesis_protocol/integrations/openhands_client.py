"""Ask OpenHands to work on something - from inside GLUTEN.

The OpenHands agent can call GLUTEN's HTTP API; this is the other direction.
It is deliberately narrow, because "give the entity a network tool" is exactly
how an agent gains authority it should not have:

- one allowlisted endpoint on one allowlisted repo, not an HTTP client
- owner-only at the call site, an hourly cap, and a length cap
- an instruction is not an approval: the conversation opens a *pull request*,
  and nothing merges until the owner runs ``/approve``
- nothing here can merge, deploy, rotate a secret or change permissions

It is not registered as ``api.call`` (which is forbidden on purpose); it is a
single-purpose client with a name that says what it does.
"""

import json
import os
import time
import urllib.error
import urllib.request
from typing import Dict, List, Optional

BASE_URL = os.environ.get("OPENHANDS_BASE_URL", "https://app.all-hands.dev").rstrip("/")
API_KEY = os.environ.get("OPENHANDS_API_KEY", "")
REPO = os.environ.get("GENESIS_REPO", "aakash00a1-byte/Genesis-protocol-")
BRANCH = os.environ.get("GENESIS_WORK_BRANCH", "main")

MAX_INSTRUCTION_CHARS = 2000
# A one-word instruction starts a sandbox and spends credit for nothing. The
# floor exists because this module was first exercised with the word "test".
MIN_INSTRUCTION_CHARS = 8
HOURLY_LIMIT = 5
_DISPATCHES: List[float] = []


def is_configured() -> bool:
    """True when a key is present. Presence is not proof the key is valid."""
    return bool(API_KEY)


def _classify(exc: Exception) -> str:
    """A short reason that never carries the key or the response body."""
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code in (401, 403):
            return "key rejected (401/403) - rotate OPENHANDS_API_KEY"
        return f"http {exc.code}"
    if isinstance(exc, urllib.error.URLError):
        return "unreachable from this host"
    return type(exc).__name__


def _recent() -> List[float]:
    cutoff = time.time() - 3600
    _DISPATCHES[:] = [t for t in _DISPATCHES if t > cutoff]
    return _DISPATCHES


def dispatch(instruction: str, timeout: int = 30) -> Dict:
    """Start an OpenHands conversation for `instruction`. Never raises."""
    text = (instruction or "").strip()
    if not text:
        return {"ok": False, "reason": "empty instruction"}
    if len(text) < MIN_INSTRUCTION_CHARS:
        return {"ok": False, "reason": f"instruction under {MIN_INSTRUCTION_CHARS} chars"}
    if len(text) > MAX_INSTRUCTION_CHARS:
        return {"ok": False, "reason": f"instruction over {MAX_INSTRUCTION_CHARS} chars"}
    if not is_configured():
        return {"ok": False, "reason": "OPENHANDS_API_KEY is not set"}
    if len(_recent()) >= HOURLY_LIMIT:
        return {"ok": False, "reason": f"hourly cap reached ({HOURLY_LIMIT})"}

    payload = {
        "initial_message": {"content": [{"type": "text", "text": text}]},
        "selected_repository": REPO,
        "selected_branch": BRANCH,
        "title": f"GLUTEN: {text[:40]}",
    }
    req = urllib.request.Request(  # noqa: S310 - fixed OpenHands host
        f"{BASE_URL}/api/v1/app-conversations",
        data=json.dumps(payload).encode(),
        method="POST",
        headers={
            "Authorization": f"Bearer {API_KEY}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
            body = json.loads(resp.read() or b"{}")
    except Exception as exc:  # noqa: BLE001 - report, never crash the caller
        return {"ok": False, "reason": _classify(exc)}

    _recent().append(time.time())
    # POST returns a start-task id; the conversation appears under it.
    task = str(body.get("id") or body.get("app_conversation_id") or "")
    return {
        "ok": True,
        "task_id": task,
        "url": f"{BASE_URL}/conversations" if not task else f"{BASE_URL}/conversations/{task}",
        "note": "a pull request comes back for approval; nothing merges without /approve",
    }


def status() -> Dict:
    """What the entity is allowed to say about this capability."""
    return {
        "configured": is_configured(),
        "repo": REPO,
        "branch": BRANCH,
        "hourly_limit": HOURLY_LIMIT,
        "min_instruction_chars": MIN_INSTRUCTION_CHARS,
        "dispatched_last_hour": len(_recent()),
        "can_merge": False,
        "can_deploy": False,
    }

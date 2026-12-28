"""Authenticated two-way conversation bridge for Genesis <-> OpenHands Cloud.

Uses the documented agent-server conversation event API for sending messages
and the OpenHands V1 app API for reading persisted conversation events.
No merge, deploy, secret, or permission operation is exposed here.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

BASE_URL = os.environ.get("OPENHANDS_BASE_URL", "https://app.all-hands.dev").rstrip("/")
API_KEY = os.environ.get("OPENHANDS_API_KEY", "")
MAX_MESSAGE_CHARS = 4000
EVENTS_LIMIT = 100


class OpenHandsBridgeError(RuntimeError):
    """A safe-to-display bridge failure; never contains credentials or bodies."""


def _request(url: str, *, method: str = "GET", payload: dict | None = None,
             headers: dict | None = None, timeout: int = 30) -> Any:
    request_headers = {"Accept": "application/json", **(headers or {})}
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        request_headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=request_headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:  # noqa: S310
            raw = response.read()
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            reason = f"OpenHands rejected authentication (HTTP {exc.code})"
        else:
            reason = f"OpenHands HTTP {exc.code}"
        raise OpenHandsBridgeError(reason) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise OpenHandsBridgeError(f"OpenHands connection failed: {type(exc).__name__}") from None
    try:
        return json.loads(raw or b"{}")
    except (ValueError, TypeError):
        raise OpenHandsBridgeError("OpenHands returned invalid JSON") from None


def _cloud_headers() -> dict[str, str]:
    if not API_KEY:
        raise OpenHandsBridgeError("OPENHANDS_API_KEY is not configured")
    return {"Authorization": f"Bearer {API_KEY}"}


def get_conversation(conversation_id: str) -> dict:
    """Fetch the Cloud conversation record and validate its identifier."""
    cid = str(conversation_id or "").strip()
    if not cid or len(cid) > 200 or "/" in cid:
        raise OpenHandsBridgeError("invalid conversation_id")
    result = _request(
        f"{BASE_URL}/api/v1/app-conversations?{urllib.parse.urlencode({'ids': cid})}",
        headers=_cloud_headers(),
    )
    if isinstance(result, list):
        rows = result
    elif isinstance(result, dict):
        rows = result.get("items") or ([result] if result.get("id") == cid else [])
    else:
        rows = []
    for row in rows:
        if isinstance(row, dict) and str(row.get("id") or row.get("app_conversation_id")) == cid:
            return row
    raise OpenHandsBridgeError("conversation not found or not accessible")


def _agent_server(conversation: dict) -> tuple[str, str]:
    key = conversation.get("session_api_key")
    url = conversation.get("agent_server_url")
    if not url:
        conversation_url = str(conversation.get("conversation_url") or "")
        marker = "/api/conversations/"
        if marker in conversation_url:
            url = conversation_url.split(marker, 1)[0]
    if not isinstance(url, str) or not url.startswith("https://") or not isinstance(key, str) or not key:
        raise OpenHandsBridgeError("conversation sandbox is not available for messaging")
    return url.rstrip("/"), key


def send_message(conversation_id: str, message: str, *, timeout: int = 30) -> dict:
    """Send a Genesis user turn to an existing OpenHands conversation.

    The message is persisted first with run=False, then the agent run is
    triggered separately. If the trigger fails, message_saved=True is returned
    in the raised error text so callers do not blindly resend a duplicate.
    """
    text = (message or "").strip()
    if not text:
        raise OpenHandsBridgeError("message is empty")
    if len(text) > MAX_MESSAGE_CHARS:
        raise OpenHandsBridgeError(f"message exceeds {MAX_MESSAGE_CHARS} characters")
    conversation = get_conversation(conversation_id)
    base, session_key = _agent_server(conversation)
    headers = {"X-Session-API-Key": session_key}
    event = _request(
        f"{base}/api/conversations/{urllib.parse.quote(conversation_id, safe='')}/events",
        method="POST",
        payload={"role": "user", "content": [{"type": "text", "text": text}], "run": False},
        headers=headers,
        timeout=timeout,
    )
    try:
        run_result = _request(
            f"{base}/api/conversations/{urllib.parse.quote(conversation_id, safe='')}/run",
            method="POST",
            payload={},
            headers=headers,
            timeout=timeout,
        )
    except OpenHandsBridgeError as exc:
        raise OpenHandsBridgeError(
            f"message_saved=True; agent_run_trigger_failed: {exc}"
        ) from None
    return {"ok": True, "conversation_id": conversation_id,
            "message_event_id": event.get("id") if isinstance(event, dict) else None,
            "run": run_result}


def _message_text(event: dict) -> str:
    message = event.get("message")
    if isinstance(message, str):
        return message
    if isinstance(message, dict):
        content = message.get("content")
    else:
        content = event.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            str(part.get("text", "")) for part in content if isinstance(part, dict)
        )
    return ""


def read_replies(conversation_id: str, *, known_event_ids: set[str] | None = None,
                 limit: int = EVENTS_LIMIT) -> list[dict]:
    """Read assistant replies from the shared OpenHands transcript.

    Pass previously processed event IDs to make repeated polling idempotent.
    Non-message events and user messages are deliberately excluded.
    """
    cid = str(conversation_id or "").strip()
    if not cid or len(cid) > 200 or "/" in cid:
        raise OpenHandsBridgeError("invalid conversation_id")
    bounded_limit = min(EVENTS_LIMIT, max(1, int(limit)))
    query = urllib.parse.urlencode({"limit": bounded_limit})
    payload = _request(
        f"{BASE_URL}/api/v1/conversation/{urllib.parse.quote(cid, safe='')}/events/search?{query}",
        headers=_cloud_headers(),
    )
    events = payload.get("items", []) if isinstance(payload, dict) else []
    known = known_event_ids or set()
    replies = []
    for event in events if isinstance(events, list) else []:
        if not isinstance(event, dict) or event.get("kind") != "MessageEvent":
            continue
        if str(event.get("source", "")).lower() not in {"assistant", "agent"}:
            continue
        event_id = str(event.get("id") or "")
        text = _message_text(event).strip()
        if not event_id or event_id in known or not text:
            continue
        replies.append({"event_id": event_id, "text": text,
                        "timestamp": event.get("timestamp")})
    return replies

"""Say which role handled a chat turn - and never claim one that did not.

The chat path runs a set of tools (web_search, calculator, ...). This module
connects the two: it routes the question to a role, and then reports a role in
the reply **only when one of that role's own tools actually ran**. A question
that routes to a role but runs nothing says nothing, and a privileged request
is refused out loud instead of being quietly routed.

The router is deterministic (no model call), so the same question always
reports the same role.
"""
from __future__ import annotations

from typing import Dict, Iterable, Optional

from genesis_protocol.roles.catalog import get_role
from genesis_protocol.roles.router import route


def chat_role(query: str) -> Dict[str, object]:
    """Route a chat question. Read-only and cheap: keyword scoring only."""
    try:
        routing = route(query)
    except Exception as exc:  # routing must never break a reply
        return {"role_id": None, "refused": False, "reason": f"{type(exc).__name__}: {exc}",
                "tools": [], "display_name": "", "confidence": 0.0, "matched": []}

    role = get_role(routing.role_id) if routing.role_id else None
    return {
        "role_id": routing.role_id,
        "display_name": role.display_name if role else "",
        "confidence": routing.confidence,
        "reason": routing.reason,
        "matched": list(routing.matched),
        "refused": routing.refused,
        "tools": list(role.tools) if role else [],
    }


def role_ran(routing: Optional[Dict[str, object]], tools_used: Optional[Iterable[str]]) -> bool:
    """True only when one of the routed role's own tools actually ran.

    The routed role is not the role that did the work: routing a task to
    ``recovery`` and then running nothing means recovery did nothing, and the
    JSON must not imply otherwise.
    """
    if not routing or routing.get("refused") or not routing.get("role_id"):
        return False
    granted = set(routing.get("tools") or [])
    return any(tool in granted for tool in (tools_used or []))


def role_footer(routing: Optional[Dict[str, object]], tools_used: Optional[Iterable[str]]) -> str:
    """One deterministic line naming the role that ran a tool, or the refusal.

    ``tools_used`` is what the chat path actually executed. A role whose tools
    did not run is never named, so the reply cannot imply work that did not
    happen.
    """
    if not routing:
        return ""
    if routing.get("refused"):
        return (
            "\n\n---\nRole check: refused. "
            f"{routing.get('reason') or 'a privileged operation is never routed to a role'}. "
            "This one needs the owner, not an agent."
        )
    role_id = routing.get("role_id")
    if not role_id:
        return ""
    if not role_ran(routing, tools_used):
        return ""
    granted = set(routing.get("tools") or [])
    used = [tool for tool in (tools_used or []) if tool in granted]
    name = routing.get("display_name") or role_id
    return f"\n\n---\nRole: {name} ({role_id}) ran {', '.join(used)}."

"""The runner a mission needs in order to do anything (V7 P10 wiring).

``MissionManager`` plans, delegates, verifies and replans, but it deliberately
refuses to invent work: it takes a ``runner`` callable. Until now no production
code supplied one, so a mission could be planned and never executed - which is
why "autonomous" was not an honest word for this system.

This module is that runner, and it is deliberately narrow:

* a task goal names **one** operation from an allow-list (``search: ...``,
  ``calc: ...``, ``recall: ...``, ``note: ...``, ``task: ...``, ``skills: ...``,
  ``read: ...``);
* the operation runs through the canonical ``ToolRegistry.execute_authorized``,
  so the canonical ``AgentPolicy`` decides - this module adds no second policy;
* an unrecognised goal is refused instead of guessed, so a task the runner does
  not understand fails loudly rather than reporting invented success;
* nothing here can merge, deploy, rotate a secret or write to ``main``: the
  allow-list contains no such tool, and the policy check refuses a restricted
  tool for a caller who is not the owner.
"""
from __future__ import annotations

import json
from typing import Any, Callable, Dict, Optional, Tuple

MAX_SUMMARY_CHARS = 1500


def _web_search(query: str) -> Tuple[str, Dict[str, Any]]:
    return "web_search", {"query": query}


def _calculator(expression: str) -> Tuple[str, Dict[str, Any]]:
    return "calculator", {"expression": expression}


def _memory_search(query: str) -> Tuple[str, Dict[str, Any]]:
    return "memory_search", {"query": query}


def _note(text: str) -> Tuple[str, Dict[str, Any]]:
    return "notes", {"action": "add", "content": text}


def _task(name: str) -> Tuple[str, Dict[str, Any]]:
    return "task_manager", {"action": "add", "name": name}


def _skills(query: str) -> Tuple[str, Dict[str, Any]]:
    return "skill_search", {"query": query}


def _read(path: str) -> Tuple[str, Dict[str, Any]]:
    return "file_reader", {"path": path}


OPERATIONS: Dict[str, Callable[[str], Tuple[str, Dict[str, Any]]]] = {
    "search": _web_search,
    "calc": _calculator,
    "recall": _memory_search,
    "note": _note,
    "task": _task,
    "skills": _skills,
    "read": _read,
}


def parse_goal(goal: str) -> Tuple[Optional[str], str]:
    """Split ``"<op>: <argument>"`` into its parts.

    Returns ``(None, "")`` when the goal names no allow-listed operation. A bare
    goal is not guessed at: the caller reports the refusal, so a mission shows
    which task it could not run instead of silently doing nothing.
    """
    text = (goal or "").strip()
    if ":" not in text:
        return None, ""
    op, _, argument = text.partition(":")
    op = op.strip().lower()
    argument = argument.strip()
    if op not in OPERATIONS or not argument:
        return None, ""
    return op, argument


def _summarise(data: Any) -> str:
    """Render a tool result as text the verifier can search."""
    if isinstance(data, str):
        text = data
    elif isinstance(data, (int, float, bool)):
        text = str(data)
    else:
        try:
            text = json.dumps(data, ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            text = str(data)
    return text[:MAX_SUMMARY_CHARS]


class ToolMissionRunner:
    """Runs one mission task through the canonical tool registry."""

    def __init__(
        self,
        user_id: Optional[int] = None,
        owner_approved: bool = False,
        registry: Optional[Any] = None,
        allowed_ops: Optional[Any] = None,
    ):
        self.user_id = user_id
        self.owner_approved = owner_approved
        self._registry = registry
        # A caller may narrow the allow-list further (a scheduled target does:
        # it never reaches ``read``). It can never widen it.
        self.allowed_ops = frozenset(allowed_ops) if allowed_ops else frozenset(OPERATIONS)
        unknown = self.allowed_ops - set(OPERATIONS)
        if unknown:
            raise ValueError(f"unknown mission operations: {sorted(unknown)}")

    @property
    def registry(self) -> Any:
        if self._registry is None:
            from genesis_protocol.tools.tool_registry import get_tool_registry

            self._registry = get_tool_registry()
        return self._registry

    def __call__(self, task: Any) -> Dict[str, Any]:
        goal = getattr(task, "goal", "") or ""
        op, argument = parse_goal(goal)
        if op is None or op not in self.allowed_ops:
            return {
                "success": False,
                "error": (
                    f"no allow-listed operation in task goal: {goal[:120]!r}; "
                    f"use one of {', '.join(sorted(self.allowed_ops))}: <argument>"
                ),
            }

        tool_name, params = OPERATIONS[op](argument)
        result = self.registry.execute_authorized(
            self.user_id, tool_name, params, owner_approved=self.owner_approved
        )
        if not result.get("success"):
            return {
                "success": False,
                "tool": tool_name,
                "error": result.get("error") or "tool failed",
                "denied": bool(result.get("denied")),
            }
        payload = {key: value for key, value in result.items() if key != "success"}
        return {
            "success": True,
            "tool": tool_name,
            "operation": op,
            "summary": _summarise(payload),
            "data": payload,
        }


__all__ = ["ToolMissionRunner", "OPERATIONS", "parse_goal"]

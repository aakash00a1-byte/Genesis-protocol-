"""Extra GLUTEN commands for the Telegram/web surfaces.

These commands report *runtime* facts, not a hardcoded blurb, so the Telegram
answer matches ``/api/identity`` and ``/api/capabilities``:

* ``/capabilities`` - tools GLUTEN can actually run, with permission levels.
* ``/github``       - read-only GitHub connection status for this repository.
* ``/prs``          - open pull requests on the repository.
* ``/task <goal>``  - create a *bounded* task record (owner only). This does
  not run a long autonomous job; it records the goal in the durable task store
  so ``/task_status`` can show it, and reports the real task id.
* ``/task_status [id]`` - show a task's durable state, or list recent tasks.
* ``/target ...``   - standing mission targets: list, add, on, off, rm, tick
  (owner only). A target is the owner's standing instruction, so creating one
  spawns autonomous runs; only the owner may do that.

Design rules match the rest of the agentic layer: fail closed, never reveal a
secret, never merge/push/deploy, and report ``UNKNOWN`` rather than guess.
``/task`` is owner-gated because it writes durable state; the read-only
commands are available to any sender the webhook already accepted.
"""
from __future__ import annotations

from typing import Any, Callable

HELP_LINES = (
    "GLUTEN commands:\n"
    "/status - runtime status (provider, tools, mode)\n"
    "/capabilities - tools GLUTEN can actually run\n"
    "/github - GitHub connection status (read-only)\n"
    "/prs - open pull requests (read-only)\n"
    "/task <goal> - record a bounded task (owner)\n"
    "/task_status [id] - task state (owner)\n"
    "/target - standing targets (owner)\n"
    "/target add <name> <op: arg> [every <min>] [max <runs/day>] (owner)\n"
    "/target off|on|rm <id|name> - control a target (owner)\n"
    "/target tick - run the targets that are due (owner)\n"
    "/do <instruction> - order work that opens a PR (owner)\n"
    "/tasks - list work orders (owner)\n"
    "/updates - pending agent proposals (owner)\n"
    "/approve <id> - approve an update (owner)\n"
    "/reject <id> - reject an update (owner)\n"
    "/council <question> - ask several models at once\n"
    "/help - this list"
)

# Commands this module answers. ``/help`` is handled by the updates transport,
# which already owns the approval-command help; this list is only for the
# extra commands added here.
_EXTRA_VERBS = {"status", "capabilities", "github", "prs", "task", "task_status", "target"}


def is_extra_command(text: str) -> bool:
    """True when ``text`` is one of the commands this module answers."""
    if not isinstance(text, str):
        return False
    head = text.strip().split(maxsplit=1)[0].lower()
    return head in {f"/{v}" for v in _EXTRA_VERBS}


def _verb_arg(text: str) -> tuple[str, str]:
    parts = text.strip().split(maxsplit=1)
    verb = parts[0].lstrip("/").lower()
    arg = parts[1].strip() if len(parts) > 1 else ""
    return verb, arg


def format_capabilities() -> str:
    """Tools GLUTEN can actually run, grouped by permission. Runtime facts."""
    from genesis_protocol.agentic.identity import describe_runtime

    runtime = describe_runtime()
    tools = runtime.get("tools") or []
    if not tools:
        return "Capabilities: UNKNOWN (tool registry not readable)"

    by_perm: dict[str, list[str]] = {}
    for tool in tools:
        by_perm.setdefault(str(tool.get("permission", "unknown")), []).append(str(tool.get("name")))

    lines = [f"GLUTEN tools: {len(tools)} registered"]
    for perm in sorted(by_perm):
        names = sorted(by_perm[perm])
        lines.append(f"  [{perm}] {', '.join(names)}")

    available = runtime.get("providers_available") or []
    unavailable = runtime.get("providers_unavailable") or []
    lines.append(f"Providers available: {', '.join(available) if available else 'none'}")
    if unavailable:
        reasons = "; ".join(f"{u.get('name')}: {u.get('reason')}" for u in unavailable)
        lines.append(f"Providers unavailable: {reasons}")
    lines.append(f"Owner configured: {runtime.get('owner_configured')}")
    lines.append(
        "Limits: code exec "
        f"{runtime.get('limits', {}).get('code_execution_timeout_s')}s, "
        f"{runtime.get('limits', {}).get('code_execution_memory_mb')}MB, "
        f"{runtime.get('limits', {}).get('code_execution_cpu_s')}s CPU"
    )
    lines.append("Restricted tools need the owner; GLUTEN cannot grant itself access.")
    return "\n".join(lines)


def format_status() -> str:
    """Runtime status, read from the same source as /api/identity."""
    from genesis_protocol.agentic.identity import describe_runtime

    runtime = describe_runtime()
    provider = runtime.get("default_provider") or "none"
    model = runtime.get("default_model") or "unknown"
    tools = runtime.get("tools") or []
    lines = [
        "GLUTEN status: ONLINE",
        f"Provider: {provider}",
        f"Model: {model}",
        f"Tools registered: {len(tools)}",
        f"Owner configured: {runtime.get('owner_configured')}",
        "Background autonomy: OFF (no scheduler; execution is caller-driven)",
    ]
    return "\n".join(lines)


def format_github(*, http: Callable[[str], Any] | None = None) -> str:
    from genesis_protocol.integrations.github_status import format_status, status

    return format_status(status(http=http))


def format_prs(*, http: Callable[[str], Any] | None = None) -> str:
    from genesis_protocol.integrations.github_status import status

    data = status(http=http)
    if not data.get("connected"):
        return f"GitHub: NOT CONNECTED\nReason: {data.get('reason')}"
    if data.get("pulls_error"):
        return f"Open PRs: UNKNOWN ({data['pulls_error']})"
    pulls = data.get("pulls") or []
    if not pulls:
        return f"Open PRs: 0 on {data.get('repo')}"
    lines = [f"Open PRs: {len(pulls)} on {data.get('repo')}"]
    for p in pulls[:15]:
        mark = " (draft)" if p.get("draft") else ""
        lines.append(f"#{p.get('number')} {p.get('title')}{mark}")
    return "\n".join(lines)


def create_task(user_id: int, goal: str) -> str:
    """Record a bounded task. Never runs an open-ended job from a chat command."""
    if not goal:
        return "Kya task banana hai? Bhejo: /task <goal>"
    from genesis_protocol.agentic.tasks import get_task_store

    store = get_task_store()
    task = store.create(int(user_id), goal[:500])
    return (
        f"Task {task.id} record ho gaya (state: {task.state}).\n"
        f"Goal: {goal[:200]}\n"
        "Ye ek bounded record hai - long autonomous job nahi chalaya. "
        "Progress: /task_status " + task.id
    )


def task_status(user_id: int, task_id: str) -> str:
    from genesis_protocol.agentic.tasks import get_task_store

    store = get_task_store()
    if task_id:
        task = store.get(int(user_id), task_id)
        if task is None:
            return f"Task '{task_id}' nahi mila."
        lines = [f"Task {task.id} [{task.state}]", f"Goal: {task.goal}"]
        if task.steps:
            lines.append(f"Steps: {len(task.steps)}")
            for step in task.steps[-5:]:
                mark = "ok" if step.get("success") else "fail"
                lines.append(f"  #{step.get('index')} {step.get('type')} {mark}")
        else:
            lines.append("Steps: 0 (nothing executed yet)")
        return "\n".join(lines)

    tasks = store.list_tasks(int(user_id))
    if not tasks:
        return "Koi task nahi hai. Banao: /task <goal>"
    lines = [f"{len(tasks)} task(s):"]
    for task in tasks[-10:]:
        lines.append(f"  {task.id} [{task.state}] {task.goal[:60]}")
    lines.append("Detail: /task_status <id>")
    return "\n".join(lines)


def _target_help() -> str:
    return (
        "Targets (owner):\n"
        "/target - list\n"
        "/target add <name> <op: arg> [every <min>] [max <runs/day>]\n"
        "/target off|on|rm <id|name>\n"
        "/target tick - run the targets that are due\n"
        "Operations a target may use: " + ", ".join(sorted(_scheduled_ops())) + "\n"
        "Form: search: ai news | calc: 6*7 | recall: budget | note: text | "
        "task: name | skills: query"
    )


def _scheduled_ops() -> set:
    from genesis_protocol.mission import SCHEDULED_OPERATIONS

    return set(SCHEDULED_OPERATIONS)


def _find_target(store, key: str):
    """Resolve a target by id or by exact name (case-insensitive)."""
    key = (key or "").strip()
    if not key:
        return None
    exact = store.get(key)
    if exact is not None:
        return exact
    for target in store.list():
        if target.name.lower() == key.lower():
            return target
    return None


def _parse_target_add(arg: str) -> tuple[str, str, dict]:
    """Split ``<name> <goal> [every N] [max N]`` into its parts.

    Telegram delivers plain text, so the trailing markers are stripped rather
    than trusted, and a goal may be quoted or bare. The goal keeps any internal
    spaces - ``calc: 6*7`` and ``note: a longer sentence`` both work.
    """
    import re

    text = (arg or "").strip()
    if not text:
        raise ValueError("missing target name")
    parts = text.split(maxsplit=1)
    name = parts[0].strip().strip('"')
    rest = parts[1].strip() if len(parts) > 1 else ""

    options = {"every_minutes": 360, "max_runs_per_day": 4}
    markers = (("every_minutes", r"\bevery\s+(\d+)\s*$"),
               ("max_runs_per_day", r"\bmax\s+(\d+)\s*$"))
    # Both markers may appear in either order, so strip until neither matches.
    stripped = True
    while stripped:
        stripped = False
        for key, pattern in markers:
            match = re.search(pattern, rest, re.IGNORECASE)
            if match:
                options[key] = max(1, int(match.group(1)))
                rest = rest[: match.start()].strip()
                stripped = True
                break

    goal = rest.strip().strip('"').strip("'").strip()
    if not goal:
        raise ValueError("missing goal (use e.g. calc: 6*7)")
    return name, goal, options


def format_targets() -> str:
    from genesis_protocol.mission import TargetStore

    targets = TargetStore().list()
    if not targets:
        return ("Koi standing target nahi hai. Banane ke liye:\n"
                "/target add daily calc: 6*7 every 360 max 4")
    lines = [f"Standing targets ({len(targets)}):"]
    for index, target in enumerate(targets, 1):
        state = "on" if target.enabled else "off"
        last = target.last_status or "never"
        lines.append(
            f"{index}. {target.name} [{target.target_id}] ({state})\n"
            f"   {target.goal}\n"
            f"   every {target.every_minutes}min, max {target.max_runs_per_day}/day, "
            f"ran today {target.runs_today}, last: {last}"
        )
    return "\n".join(lines)


def target_command(arg: str) -> str:
    """Answer ``/target ...``. Owner gating happens in the caller."""
    from genesis_protocol.mission import (
        FAILED_STATUSES,
        MissionScheduler,
        TargetError,
        TargetStore,
    )

    text = (arg or "").strip()
    if not text or text.lower() in {"list", "ls"}:
        return format_targets()

    sub, _, rest = text.partition(" ")
    sub = sub.lower()
    rest = rest.strip()

    if sub == "add":
        try:
            name, goal, options = _parse_target_add(rest)
        except ValueError as exc:
            return f"{exc}\n\n{_target_help()}"
        op = goal.split(":", 1)[0].strip().lower()
        if op not in _scheduled_ops():
            return (f"Ye goal ek scheduled target me nahi chal sakta: {goal!r}\n"
                    f"Allowed: {', '.join(sorted(_scheduled_ops()))}\n"
                    "A timer restricted tool (jaise read:) ko nahi chhu sakta.")
        try:
            target = TargetStore().add(name=name, goal=goal, **options)
        except (TargetError, TypeError, ValueError) as exc:
            return f"Target nahi bana: {exc}"
        return (f"Target bana: {target.name} [{target.target_id}]\n"
                f"{target.goal}\n"
                f"Har {target.every_minutes} min, max {target.max_runs_per_day}/din.\n"
                "Agle tick me chalega (~15 min), ya abhi: /target tick")

    if sub in {"off", "on"}:
        store = TargetStore()
        target = _find_target(store, rest)
        if target is None:
            return f"Target nahi mila: {rest or '(id/naam do)'}"
        target.enabled = sub == "on"
        store.save()
        return f"Target {target.name} {'on' if target.enabled else 'off'} kar diya."

    if sub in {"rm", "remove", "delete"}:
        store = TargetStore()
        target = _find_target(store, rest)
        if target is None:
            return f"Target nahi mila: {rest or '(id/naam do)'}"
        store.remove(target.target_id)
        return f"Target {target.name} [{target.target_id}] hata diya."

    if sub == "tick":
        result = MissionScheduler().tick()
        ran = result.get("ran") or []
        if not ran:
            return "Koi target due nahi hai (ya sab off hain)."
        lines = [f"{len(ran)} target chale:"]
        for item in ran:
            lines.append(f"- {item.get('name')}: {item.get('status')} "
                         f"({item.get('steps_used', 0)} step)")
            # A manual tick consumes the alert state, so the reason has to be
            # in this reply or it is lost.
            if item.get("status") in FAILED_STATUSES and item.get("error"):
                lines.append(f"  {item['error']}")
        return "\n".join(lines)

    return _target_help()


def handle_extra_command(
    text: str,
    *,
    user_id: int,
    is_owner: bool,
    http: Callable[[str], Any] | None = None,
) -> str | None:
    """Answer an extra command, or return ``None`` if ``text`` is not one.

    ``is_owner`` gates the commands that write durable state (``/task``), read
    task state (``/task_status``) or spawn autonomous runs (``/target``). The read-only informational commands
    (``/capabilities``, ``/github``, ``/prs``) are not owner-gated, matching
    the public, secret-free ``/api/identity``.
    """
    if not is_extra_command(text):
        return None
    verb, arg = _verb_arg(text)

    if verb == "status":
        # A bare /status is GLUTEN's runtime status. "/status <id>" is the
        # updates transport's update-lookup, so leave that form to it.
        if arg:
            return None
        return format_status()
    if verb == "capabilities":
        return format_capabilities()
    if verb == "github":
        return format_github(http=http)
    if verb == "prs":
        return format_prs(http=http)

    # Targets spawn autonomous runs, so only the owner may touch them.
    if verb == "target":
        if not is_owner:
            return "Ye command sirf owner ke liye hai."
        return target_command(arg)

    # Task commands write/read per-user durable state: owner only, fail closed.
    if verb in {"task", "task_status"}:
        if not is_owner:
            return "Ye command sirf owner ke liye hai."
        if verb == "task":
            return create_task(user_id, arg)
        return task_status(user_id, arg)

    return None

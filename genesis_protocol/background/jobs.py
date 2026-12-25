"""Real work for the background loop.

``work.py`` is the read-only catalog: it inspects subsystems and reports. This
module is the next step - jobs that *produce* something: discoveries read from
public feeds, entities learned into the knowledge graph, mission plans proposed,
provider health recorded, a journal written.

The authority boundary does not move. Every job here writes only inside ``data/``
and every one declares a non-privileged operation, so a job that grows into
something privileged is refused at construction by
:class:`~genesis_protocol.background.work.ReadOnlyWorkSource`.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from genesis_protocol.background.work import WorkItem

DATA_DIR = Path(os.environ.get("GLUTEN_DATA_DIR", "data"))
FEED_FILE = DATA_DIR / "work_feed.jsonl"
DISCOVERY_FILE = DATA_DIR / "discoveries.jsonl"
MISSION_FILE = DATA_DIR / "mission_proposals.jsonl"
HEALTH_FILE = DATA_DIR / "provider_health.jsonl"
SKILL_FILE = DATA_DIR / "skill_audit.jsonl"
STATE_FILE = DATA_DIR / "work_state.json"

TOPICS = [
    "artificial intelligence",
    "India technology",
    "open source AI model release",
    "semiconductors",
    "space science",
    "cybersecurity",
]

MISSION_GOALS = [
    "Survey this week's AI model releases and note which ones our keys can serve",
    "Find every configured provider whose model id is retired and propose a replacement",
    "List the capabilities the UI claims that no API actually backs",
    "Grow the knowledge graph around one topic per day, with a source for every node",
]

ENTITY_STOPWORDS = {
    "The", "A", "An", "And", "But", "For", "From", "How", "In", "Is", "It", "New",
    "Of", "On", "Or", "That", "This", "To", "Why", "What", "When", "Where", "Who",
    "Will", "With", "You", "Your", "After", "Before", "Here", "Now", "Today",
}

_ENTITY = re.compile(r"\b([A-Z][A-Za-z0-9&.'-]*(?:\s+[A-Z][A-Za-z0-9&.'-]*){0,3})\b")


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def _append(path: Path, entry: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _tail(path: Path, limit: int = 20) -> List[Dict[str, Any]]:
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-limit:]
    out = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except Exception:  # noqa: BLE001 - a torn line must not break the feed
            continue
    return out


def read_feed(limit: int = 30) -> List[Dict[str, Any]]:
    """Newest first, for the UI."""
    return list(reversed(_tail(FEED_FILE, limit)))


def _state() -> Dict[str, Any]:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return {}
    return {}


def _save_state(state: Dict[str, Any]) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")


def _due(job: str, cooldown_s: float, state: Dict[str, Any]) -> bool:
    return time.time() - float(state.get("last_run", {}).get(job, 0)) >= cooldown_s


def _mark(job: str, state: Dict[str, Any]) -> None:
    state.setdefault("last_run", {})[job] = time.time()
    _save_state(state)


# --------------------------------------------------------------------- jobs

def discovery_scan(state: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Read a public news feed for the next topic and keep what is new."""
    state = state if state is not None else _state()
    topic_index = int(state.get("topic_cursor", 0))
    topic = TOPICS[topic_index % len(TOPICS)]
    state["topic_cursor"] = topic_index + 1
    _save_state(state)

    url = ("https://news.google.com/rss/search?q=" + urllib.parse.quote(topic)
           + "&hl=en-IN&gl=IN&ceid=IN:en")
    request = urllib.request.Request(url, headers={"User-Agent": "GenesisProtocol/2.0"})
    with urllib.request.urlopen(request, timeout=15) as response:
        body = response.read().decode("utf-8", errors="replace")

    items = re.findall(r"<item>(.*?)</item>", body, re.S)[:8]
    known = {(entry.get("title") or "").strip() for entry in _tail(DISCOVERY_FILE, 500)}
    stored: List[Dict[str, Any]] = []
    for raw in items:
        title = re.search(r"<title>(.*?)</title>", raw, re.S)
        link = re.search(r"<link>(.*?)</link>", raw, re.S)
        published = re.search(r"<pubDate>(.*?)</pubDate>", raw, re.S)
        if not title:
            continue
        clean = re.sub(r"<!\[CDATA\[(.*?)\]\]>", r"\1", title.group(1)).strip()
        if not clean or clean in known:
            continue
        entry = {
            "ts": _utcnow(), "topic": topic, "title": clean[:300],
            "url": (link.group(1).strip() if link else "")[:500],
            "published": (published.group(1).strip() if published else ""),
            "label": _label(clean),
        }
        _append(DISCOVERY_FILE, entry)
        stored.append(entry)
        known.add(clean)  # a feed can repeat a title inside one response

    return {"topic": topic, "found": len(items), "stored": len(stored),
            "sample": [item["title"] for item in stored[:3]]}


def _label(title: str) -> str:
    try:
        from genesis_protocol.integrations.source_credibility import classify
        result = classify(title, "", "")
        return str(result.get("label") or "developing")
    except Exception:  # noqa: BLE001 - labelling is a nicety, not a requirement
        return "unlabelled"


def knowledge_extract(state: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Turn recent text into graph nodes and edges, each with its source."""
    from genesis_protocol.knowledge.graph import get_knowledge_graph

    graph = get_knowledge_graph()
    learned = {"entities": 0, "relations": 0}
    sources = 0
    for entry in _tail(DISCOVERY_FILE, 12):
        names = _entities(entry.get("title", ""))
        if not names:
            continue
        counts = graph.learn(names, relation="mentioned-with",
                             source=entry.get("url") or entry.get("title", "")[:120])
        learned["entities"] += counts["entities"]
        learned["relations"] += counts["relations"]
        sources += 1
    return {"sources": sources, **learned, "graph": graph.stats()["nodes"]}


def _entities(text: str) -> List[str]:
    seen: List[str] = []
    for match in _ENTITY.finditer(text or ""):
        name = match.group(1).strip(" .,'")
        if len(name) < 3 or name in ENTITY_STOPWORDS:
            continue
        if name not in seen:
            seen.append(name)
        if len(seen) >= 6:
            break
    return seen


def memory_review() -> Dict[str, Any]:
    """Report what durable memory holds, and what it disagrees about."""
    try:
        from genesis_protocol.agentic.memory import DurableMemory
    except Exception:  # noqa: BLE001 - memory is optional at runtime
        return {"available": False, "reason": "durable memory store is not importable"}
    try:
        store = DurableMemory()
        items = store.list(user_id=0, limit=200) if hasattr(store, "list") else []
        by_state: Dict[str, int] = {}
        for item in items:
            key = str(getattr(item, "verification", "unknown"))
            by_state[key] = by_state.get(key, 0) + 1
        return {"available": True, "items": len(items), "by_verification": by_state}
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "reason": type(exc).__name__}


def mission_propose(state: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Plan one mission goal. Planning never executes anything."""
    from genesis_protocol.mission.planner import plan

    state = state if state is not None else _state()
    index = int(state.get("mission_cursor", 0))
    goal = MISSION_GOALS[index % len(MISSION_GOALS)]
    state["mission_cursor"] = index + 1
    _save_state(state)
    mission = plan(f"mission-{int(time.time())}", goal)
    record = {
        "ts": _utcnow(), "goal": goal, "tasks": len(mission.tasks),
        "mission_id": mission.mission_id,
        "steps": [{"id": task.task_id, "goal": task.goal} for task in mission.tasks[:8]],
        "executed": False,
    }
    _append(MISSION_FILE, record)
    return record


def provider_probe_job() -> Dict[str, Any]:
    """Record which providers answered a real request."""
    from genesis_protocol.integrations import provider_probe

    results = {}
    for name in ("openai", "deepseek", "nvidia", "orcarouter", "huggingface"):
        try:
            report = provider_probe.probe(name, timeout=10.0)
            results[name] = {"ok": bool(report.get("ok")), "reason": report.get("reason", "")[:120]}
        except Exception as exc:  # noqa: BLE001
            results[name] = {"ok": False, "reason": f"{type(exc).__name__}"}
    entry = {"ts": _utcnow(), "providers": results,
             "working": sum(1 for r in results.values() if r["ok"])}
    _append(HEALTH_FILE, entry)
    return entry


def journal_write(state: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """One honest line about where things stand."""
    from genesis_protocol.knowledge.graph import get_knowledge_graph

    graph = get_knowledge_graph().stats()
    discoveries = _tail(DISCOVERY_FILE, 1000)
    missions = _tail(MISSION_FILE, 100)
    entry = {"ts": _utcnow(), "graph": {"nodes": graph["nodes"], "edges": graph["edges"]},
             "discoveries": len(discoveries), "missions_proposed": len(missions)}
    _append(FEED_FILE, entry)
    return entry


def memory_write() -> Dict[str, Any]:
    """Keep what was discovered, as durable memory with its source.

    The memory page sat at zero because nothing ever wrote to it: discovery read
    headlines and threw the text away. Each headline becomes a memory at
    ``verification="hypothesis"`` with its URL as provenance - never "verified",
    because a headline is a claim, not a fact we established.
    """
    from genesis_protocol.agentic.memory import get_agent_memory

    store = get_agent_memory()
    written, skipped = 0, 0
    seen = {str(item.get("content", "")).strip()
            for item in store.list_memories(0, kind="discovery")}
    for entry in _tail(DISCOVERY_FILE, 6)[::-1]:
        title = (entry.get("title") or "").strip()
        if not title:
            continue
        if title[:500] in seen:
            skipped += 1
            continue
        try:
            store.remember(
                user_id=0,
                content=title[:500],
                kind="discovery",
                approved=True,
                source="agent",  # MEMORY_SOURCES: user|owner|agent|task|reflection|import
                verification="hypothesis",
                confidence=0.4,
                origin="work_loop.discovery_scan",
                provenance={"url": entry.get("url", ""), "topic": entry.get("topic", ""),
                            "label": entry.get("label", ""), "ts": entry.get("ts", "")},
            )
            seen.add(title[:500])
            written += 1
        except Exception:  # noqa: BLE001 - a duplicate or a refusal is not a crash
            skipped += 1
    return {"written": written, "skipped": skipped,
            "memories": len(store.list_memories(0))}


GOAL_JOBS = (
    ("provider", "provider_probe"),
    ("model", "provider_probe"),
    ("news", "discovery_scan"),
    ("headline", "discovery_scan"),
    ("discover", "discovery_scan"),
    ("knowledge", "knowledge_extract"),
    ("graph", "knowledge_extract"),
    ("entit", "knowledge_extract"),
    ("skill", "skill_audit"),
    ("health", "diagnostics_scan"),
    ("diagnostic", "diagnostics_scan"),
    ("memory", "memory_write"),
    ("remember", "memory_write"),
    ("mission", "mission_propose"),
    ("plan", "mission_propose"),
    ("project", "project_advance"),
    ("task", "project_advance"),
)


def kind_for_goal(goal: str) -> Optional[str]:
    """The job a mission step's goal is asking for, or None if nothing matches.

    Keyword matching, not intent detection: an unmatched step is reported as
    needing the owner instead of being run as something it is not.
    """
    text = (goal or "").lower()
    for needle, job in GOAL_JOBS:
        if needle in text and job in JOBS:
            return job
    return None


def mission_run() -> Dict[str, Any]:
    """Run the newest planned mission, but only when the owner opted in.

    ``GLUTEN_MISSION_AUTORUN=1`` is the owner's consent, exactly like
    ``GLUTEN_WORK_LOOP``. Without it this reports why it did nothing - it never
    runs a mission on its own initiative.
    """
    import os

    if (os.environ.get("GLUTEN_MISSION_AUTORUN", "0").strip().lower()
            not in {"1", "true", "yes", "on"}):
        return {"success": True, "ran": False,
                "reason": "GLUTEN_MISSION_AUTORUN is not enabled (owner approval required)"}

    from genesis_protocol.mission.manager import MissionManager
    from genesis_protocol.mission.planner import plan

    record = (_tail(MISSION_FILE, 1) or [None])[-1]
    if not record:
        return {"success": True, "ran": False, "reason": "no mission has been planned yet"}

    mission = plan(record["mission_id"], record["goal"])

    def runner(task):
        # MissionTask carries a goal, not a kind, so the step is matched to a
        # real job by what it asks for. A step nothing matches needs the owner -
        # reported as such, never counted as done.
        name = kind_for_goal(task.goal)
        spec = JOBS.get(name) if name else None
        if spec is None:
            return {"success": False, "needs_owner": True,
                    "error": f"no job matches '{task.goal[:80]}'"}
        result = dict(spec["fn"]() or {})
        # Jobs report their own vocabulary (ok, stored, written...). The mission
        # verifier asks for "success", so normalise rather than let a job that
        # ran be counted as a failed step - that is what produced the endless
        # "recover:" retries.
        if "success" not in result:
            if "ok" in result:
                result["success"] = bool(result["ok"])
            else:
                result["success"] = not bool(result.get("error"))
        result.setdefault("summary", f"{task.goal}: {name} ran")
        return result

    manager = MissionManager()
    outcome = manager.run_mission(mission, owner_approved=True, runner=runner)
    waiting = [task.goal[:80] for task in mission.tasks if task.status != "done"]
    return {"success": True, "ran": True, "mission_id": record["mission_id"],
            "status": outcome.get("status"), "steps_used": outcome.get("steps_used"),
            "tasks": len(mission.tasks), "needs_owner": waiting[:3],
            "progress": (outcome.get("progress") or {}).get("percent")}


def skill_audit() -> Dict[str, Any]:
    """Prove which skills can actually run, instead of listing names.

    A skill declares the tools it needs. A declared tool that no registry can
    resolve means the skill cannot run, and saying "30 skills" without that is
    the overclaim this audit exists to stop.
    """
    from genesis_protocol.skills import get_skill_registry
    from genesis_protocol.tools.skill_tools import tools_for_skill

    registry = get_skill_registry()
    runnable, blocked = [], []
    for skill in registry.list_all_skills():
        declared = list(getattr(skill, "tools", []) or [])
        if not declared:
            blocked.append({"skill": skill.name, "missing": [], "reason": "declares no tools"})
            continue
        resolved = tools_for_skill(skill.name)
        missing = [tool for tool in declared if tool not in resolved]
        if missing:
            blocked.append({"skill": skill.name, "missing": missing, "reason": "unresolved tools"})
        else:
            runnable.append(skill.name)
    report = {"ts": _utcnow(), "total": len(runnable) + len(blocked),
              "runnable": len(runnable), "blocked": len(blocked),
              "blocked_detail": blocked[:20]}
    _append(SKILL_FILE, report)
    return report


def project_advance() -> Dict[str, Any]:
    """Run one typed task of the active project and keep the evidence."""
    from genesis_protocol.project.store import get_project_engine

    def runner(kind: str):
        spec = JOBS.get(kind)
        if spec is None:
            return None
        return spec["fn"]

    return get_project_engine().advance(runner)


def _read_only(name: str) -> Callable[[], Dict[str, Any]]:
    """Reuse the canonical read-only probe as a job, not a copy of it."""
    from genesis_protocol.background.work import READ_ONLY_JOBS

    return READ_ONLY_JOBS[name]


JOBS: Dict[str, Dict[str, Any]] = {
    "discovery_scan": {"fn": discovery_scan, "cooldown": 900, "network": True},
    "knowledge_extract": {"fn": knowledge_extract, "cooldown": 300, "network": False},
    "mission_propose": {"fn": mission_propose, "cooldown": 600, "network": False},
    "provider_probe": {"fn": provider_probe_job, "cooldown": 1800, "network": True},
    "journal_write": {"fn": journal_write, "cooldown": 900, "network": False},
    "skill_audit": {"fn": skill_audit, "cooldown": 3600, "network": False},
    "memory_write": {"fn": memory_write, "cooldown": 300, "network": False},
    "mission_run": {"fn": mission_run, "cooldown": 900, "network": False},
    "project_advance": {"fn": project_advance, "cooldown": 120, "network": False},
    # The system's own maintenance checks, interleaved so a minute of the loop is
    # never wasted waiting for a network cooldown to expire.
    "diagnostics_scan": {"fn": lambda: _read_only("diagnostics_scan")(),
                         "cooldown": 180, "network": False},
    "guardian_monitor": {"fn": lambda: _read_only("guardian_monitor")(),
                         "cooldown": 240, "network": False},
    "gate_status": {"fn": lambda: _read_only("gate_status")(),
                    "cooldown": 180, "network": False},
    "recovery_status": {"fn": lambda: _read_only("recovery_status")(),
                        "cooldown": 600, "network": False},
}


class GenesisWorkSource:
    """Rotates through the real jobs, skipping one that is not due yet."""

    def __init__(self, jobs: Optional[List[WorkItem]] = None,
                 state_path: Optional[Path] = None):
        self.state_path = state_path or STATE_FILE
        if jobs is None:
            jobs = [
                WorkItem(id=name, kind="read_only", goal=f"run {name}",
                         operation="read", payload={"cooldown": spec["cooldown"]})
                for name, spec in JOBS.items()
            ]
        self._jobs = jobs
        self._cursor = 0

    @property
    def jobs(self) -> List[WorkItem]:
        return list(self._jobs)

    def next(self) -> Optional[WorkItem]:
        """The next job that is due, or None so the runner reports an idle tick.

        Returning a job that is not due would quietly ignore every cooldown and
        let a 60-second loop hit a news feed once a minute.
        """
        if not self._jobs:
            return None
        state = _state()
        for _ in range(len(self._jobs)):
            item = self._jobs[self._cursor % len(self._jobs)]
            self._cursor += 1
            if _due(item.id, float(item.payload.get("cooldown", 300)), state):
                return item
        return None

    def execute(self, item: WorkItem) -> Dict[str, Any]:
        spec = JOBS.get(item.id)
        if spec is None:
            return {"success": False, "error": f"unknown job '{item.id}'"}
        started = time.time()
        try:
            result = spec["fn"]()
            _mark(item.id, _state())
            return {"success": True, **result,
                    "job": item.id, "elapsed_ms": int((time.time() - started) * 1000)}
        except Exception as exc:  # noqa: BLE001 - a failed job is reported, not hidden
            return {"success": False, "error": f"{type(exc).__name__}: {exc}",
                    "job": item.id, "elapsed_ms": int((time.time() - started) * 1000)}

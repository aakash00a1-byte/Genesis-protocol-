"""Graph, projects and memory as one restorable snapshot.

The Space's disk is ephemeral. ``hf_data_sync`` mirrors whole files to a private
dataset when that is configured; this module is the no-extra-secret path: it
exports the three stores as JSON, and restores each into an empty store at boot.

A snapshot is data, never code. Every field is coerced, an unreadable or
unexpected body is ignored, and a restore merges rather than replaces, so running
it twice is harmless and it never reverts a task that already progressed.
"""

from __future__ import annotations

import json
import os
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional

LOCAL_PATH = Path(os.environ.get("GLUTEN_STATE_SNAPSHOT", "data/state_snapshot.json"))
REMOTE_URL = os.environ.get(
    "GLUTEN_STATE_SNAPSHOT_URL",
    "https://raw.githubusercontent.com/aakash00a1-byte/Genesis-protocol-/"
    "graph-snapshot/data/state_snapshot.json",
)


def _graph():
    from genesis_protocol.knowledge.graph import get_knowledge_graph

    return get_knowledge_graph()


def _projects():
    from genesis_protocol.project.store import get_project_engine

    return get_project_engine()


def _memory():
    from genesis_protocol.agentic.memory import get_agent_memory

    return get_agent_memory()


def export_state() -> Dict[str, Any]:
    graph = _graph().export_data()
    return {
        "graph": {"nodes": graph["nodes"][:20000], "edges": graph["edges"][:60000]},
        "projects": _projects().export_data(),
        "memory": [
            {k: row.get(k) for k in ("content", "kind", "source", "verification",
                                     "confidence", "origin", "provenance")}
            for row in _memory().list_memories(0)
        ],
    }


def save_local(path: Optional[Path] = None) -> Dict[str, Any]:
    target = Path(path or LOCAL_PATH)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = export_state()
    target.write_text(json.dumps(payload), encoding="utf-8")
    return {"saved": str(target), "nodes": len(payload["graph"]["nodes"]),
            "projects": len(payload["projects"].get("projects") or []),
            "memories": len(payload["memory"])}


def _read_local(path: Path) -> Optional[Dict[str, Any]]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - a broken snapshot is not a startup failure
        return None
    return payload if isinstance(payload, dict) else None


def _read_remote(url: Optional[str], timeout: float = 20.0) -> Optional[Dict[str, Any]]:
    request = urllib.request.Request(url or REMOTE_URL,
                                     headers={"User-Agent": "GenesisProtocol/2.0"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8", errors="replace"))
    except Exception:  # noqa: BLE001
        return None
    return payload if isinstance(payload, dict) else None


def restore_state(path: Optional[Path] = None, url: Optional[str] = None) -> Dict[str, Any]:
    """Fill empty stores from a snapshot. Existing rows are merged, never dropped."""
    target = Path(path or LOCAL_PATH)
    payload = _read_local(target) if target.exists() else None
    source = str(target)
    if payload is None:
        payload = _read_remote(url)
        source = url or REMOTE_URL
    if payload is None:
        return {"restored": False, "reason": "no readable snapshot"}

    result: Dict[str, Any] = {"restored": True, "source": source}

    graph_payload = payload.get("graph") or {}
    if graph_payload.get("nodes") and not _graph().stats()["nodes"]:
        result["graph"] = _graph().import_data(graph_payload)

    if (payload.get("projects") or {}).get("projects"):
        result["projects"] = _projects().import_data(payload["projects"])

    memories = payload.get("memory") or []
    if memories:
        store = _memory()
        existing = {str(row.get("content", "")).strip() for row in store.list_memories(0)}
        written = 0
        for row in memories:
            content = str(row.get("content") or "").strip()[:4000]
            if not content or content in existing:
                continue
            try:
                store.remember(0, content, kind=str(row.get("kind") or "discovery"),
                               approved=True, source=str(row.get("source") or "agent"),
                               verification=str(row.get("verification") or "hypothesis"),
                               confidence=float(row.get("confidence") or 0.4),
                               origin=str(row.get("origin") or "restore"),
                               provenance=row.get("provenance")
                               if isinstance(row.get("provenance"), dict) else None)
                existing.add(content)
                written += 1
            except Exception:  # noqa: BLE001 - one refused row must not stop the restore
                continue
        result["memory"] = {"written": written}
    return result

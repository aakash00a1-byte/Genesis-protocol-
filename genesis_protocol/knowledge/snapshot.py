"""Surviving a restart on a host with no persistent disk.

The free Space wipes ``data/`` on every rebuild, so a graph that took an hour to
learn is gone in a minute. This module snapshots it and restores it at boot.

Order of preference, cheapest first:

1. ``data/graph_snapshot.json`` - written by :func:`save_local` (same container).
2. the ``graph-snapshot`` branch of the public repo, over raw.githubusercontent,
   which the Space can reach (it cannot reach every host, but it reaches this).
3. nothing - the loop simply starts learning again, and says so.

A snapshot is data, never code: it is parsed as JSON, every field is coerced, and
an unreadable or unexpected body is ignored instead of raising into startup.
"""

from __future__ import annotations

import json
import os
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional

LOCAL_PATH = Path(os.environ.get("GLUTEN_GRAPH_SNAPSHOT", "data/graph_snapshot.json"))
REMOTE_URL = os.environ.get(
    "GLUTEN_GRAPH_SNAPSHOT_URL",
    "https://raw.githubusercontent.com/aakash00a1-byte/Genesis-protocol-/"
    "graph-snapshot/data/graph_snapshot.json",
)


def save_local(graph, path: Optional[Path] = None) -> Dict[str, Any]:
    target = Path(path or LOCAL_PATH)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = graph.export_data()
    target.write_text(json.dumps(payload), encoding="utf-8")
    return {"saved": str(target), "nodes": len(payload["nodes"]), "edges": len(payload["edges"])}


def load_remote(url: Optional[str] = None, timeout: float = 20.0) -> Optional[Dict[str, Any]]:
    request = urllib.request.Request(url or REMOTE_URL,
                                     headers={"User-Agent": "GenesisProtocol/2.0"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8", errors="replace")
        payload = json.loads(body)
    except Exception:  # noqa: BLE001 - a missing snapshot is not a startup failure
        return None
    if not isinstance(payload, dict) or "nodes" not in payload:
        return None
    return payload


def restore(graph, path: Optional[Path] = None, url: Optional[str] = None) -> Dict[str, Any]:
    """Fill an empty graph from the best snapshot available."""
    if graph.stats()["nodes"]:
        return {"restored": False, "reason": "graph already has nodes"}
    target = Path(path or LOCAL_PATH)
    if target.exists():
        try:
            payload = json.loads(target.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            payload = None
        if isinstance(payload, dict) and "nodes" in payload:
            result = graph.import_data(payload)
            return {"restored": True, "source": str(target), **result}
    payload = load_remote(url)
    if payload is None:
        return {"restored": False, "reason": "no readable snapshot"}
    result = graph.import_data(payload)
    return {"restored": True, "source": url or REMOTE_URL, **result}

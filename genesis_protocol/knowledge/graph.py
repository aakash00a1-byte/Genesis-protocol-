"""A small, real knowledge graph on SQLite.

Nodes and edges carry their provenance, so a fact in here can always be traced
to the headline or memory row it came from. Nothing is invented: an entity is
added only because text named it, and an edge only because two entities appeared
together in one source.

The store is deliberately bounded - a background loop that runs every minute
must not grow a database forever.
"""

from __future__ import annotations

import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

DEFAULT_PATH = os.environ.get("GLUTEN_GRAPH_DB", "data/genesis_graph.db")
MAX_NODES = int(os.environ.get("GLUTEN_GRAPH_MAX_NODES", "20000"))
MAX_EDGES = int(os.environ.get("GLUTEN_GRAPH_MAX_EDGES", "60000"))

_SCHEMA = """
CREATE TABLE IF NOT EXISTS nodes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'entity',
    first_seen REAL NOT NULL,
    last_seen REAL NOT NULL,
    mentions INTEGER NOT NULL DEFAULT 1,
    source TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT '',
    UNIQUE(name, kind)
);
CREATE TABLE IF NOT EXISTS edges (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    src TEXT NOT NULL,
    dst TEXT NOT NULL,
    relation TEXT NOT NULL,
    weight INTEGER NOT NULL DEFAULT 1,
    last_seen REAL NOT NULL,
    source TEXT NOT NULL DEFAULT '',
    UNIQUE(src, dst, relation)
);
CREATE INDEX IF NOT EXISTS idx_nodes_name ON nodes(name);
CREATE INDEX IF NOT EXISTS idx_edges_src ON edges(src);
CREATE INDEX IF NOT EXISTS idx_edges_dst ON edges(dst);
"""


class KnowledgeGraph:
    """Nodes, relations and their provenance, in one SQLite file."""

    def __init__(self, path: Optional[str] = None):
        self.path = Path(path or DEFAULT_PATH)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(_SCHEMA)
            self._conn.commit()

    # -- writes ------------------------------------------------------------
    def add_node(self, name: str, kind: str = "entity", source: str = "",
                 detail: str = "") -> Optional[str]:
        """Record one mention. Returns the stored name, or None if unusable."""
        name = (name or "").strip()[:120]
        if len(name) < 2:
            return None
        now = time.time()
        with self._lock:
            row = self._conn.execute(
                "SELECT id, mentions FROM nodes WHERE name = ? AND kind = ?",
                (name, kind)).fetchone()
            if row is None:
                self._conn.execute(
                    "INSERT INTO nodes (name, kind, first_seen, last_seen, mentions, source, detail)"
                    " VALUES (?, ?, ?, ?, 1, ?, ?)",
                    (name, kind, now, now, source[:200], detail[:400]))
            else:
                self._conn.execute(
                    "UPDATE nodes SET mentions = mentions + 1, last_seen = ?"
                    " WHERE id = ?", (now, row["id"]))
            self._conn.commit()
            self._trim()
        return name

    def add_edge(self, src: str, dst: str, relation: str = "co-occurs",
                 source: str = "") -> bool:
        src, dst = (src or "").strip()[:120], (dst or "").strip()[:120]
        if not src or not dst or src == dst:
            return False
        now = time.time()
        with self._lock:
            existing = self._conn.execute(
                "SELECT id FROM edges WHERE src = ? AND dst = ? AND relation = ?",
                (src, dst, relation)).fetchone()
            if existing is None:
                self._conn.execute(
                    "INSERT INTO edges (src, dst, relation, weight, last_seen, source)"
                    " VALUES (?, ?, ?, 1, ?, ?)",
                    (src, dst, relation, now, source[:200]))
            else:
                self._conn.execute(
                    "UPDATE edges SET weight = weight + 1, last_seen = ? WHERE id = ?",
                    (now, existing["id"]))
            self._conn.commit()
            self._trim()
        return True

    def learn(self, entities: Iterable[str], relation: str = "co-occurs",
              source: str = "") -> Dict[str, int]:
        """Record entities that appeared together in one source."""
        kept = [name for name in (self.add_node(e, source=source) for e in entities) if name]
        edges = 0
        for i, src in enumerate(kept):
            for dst in kept[i + 1:i + 4]:
                edges += 1 if self.add_edge(src, dst, relation, source) else 0
        return {"entities": len(kept), "relations": edges}

    def _trim(self) -> None:
        """Keep the newest nodes/edges; a minute loop must not grow forever."""
        nodes = self._conn.execute("SELECT COUNT(*) AS n FROM nodes").fetchone()["n"]
        if nodes > MAX_NODES:
            self._conn.execute(
                "DELETE FROM nodes WHERE id IN (SELECT id FROM nodes ORDER BY last_seen ASC"
                " LIMIT ?)", (nodes - MAX_NODES,))
        edges = self._conn.execute("SELECT COUNT(*) AS n FROM edges").fetchone()["n"]
        if edges > MAX_EDGES:
            self._conn.execute(
                "DELETE FROM edges WHERE id IN (SELECT id FROM edges ORDER BY last_seen ASC"
                " LIMIT ?)", (edges - MAX_EDGES,))

    # -- reads -------------------------------------------------------------
    def stats(self) -> Dict[str, Any]:
        with self._lock:
            nodes = self._conn.execute("SELECT COUNT(*) AS n FROM nodes").fetchone()["n"]
            edges = self._conn.execute("SELECT COUNT(*) AS n FROM edges").fetchone()["n"]
            kinds = {row["kind"]: row["n"] for row in self._conn.execute(
                "SELECT kind, COUNT(*) AS n FROM nodes GROUP BY kind ORDER BY n DESC")}
            relations = {row["relation"]: row["n"] for row in self._conn.execute(
                "SELECT relation, COUNT(*) AS n FROM edges GROUP BY relation ORDER BY n DESC")}
            top = [dict(row) for row in self._conn.execute(
                "SELECT name, kind, mentions FROM nodes ORDER BY mentions DESC, last_seen DESC"
                " LIMIT 10")]
        return {"nodes": nodes, "edges": edges, "kinds": kinds, "relations": relations,
                "top": top, "path": str(self.path)}

    # -- snapshots ---------------------------------------------------------
    def export_data(self) -> Dict[str, Any]:
        """Everything needed to rebuild this graph elsewhere."""
        with self._lock:
            nodes = [dict(row) for row in self._conn.execute(
                "SELECT name, kind, first_seen, last_seen, mentions, source, detail FROM nodes")]
            edges = [dict(row) for row in self._conn.execute(
                "SELECT src, dst, relation, weight, last_seen, source FROM edges")]
        return {"exported_at": time.time(), "nodes": nodes, "edges": edges}

    def import_data(self, payload: Dict[str, Any], merge: bool = True) -> Dict[str, int]:
        """Rebuild from a snapshot. Idempotent: an existing node gains a mention.

        ``merge=False`` replaces the contents, which is only safe on an empty or
        discarded database.
        """
        nodes = payload.get("nodes") or []
        edges = payload.get("edges") or []
        if not merge:
            with self._lock:
                self._conn.execute("DELETE FROM edges")
                self._conn.execute("DELETE FROM nodes")
                self._conn.commit()
        added_nodes = added_edges = 0
        with self._lock:
            for node in nodes:
                name = str(node.get("name") or "").strip()[:120]
                if len(name) < 2:
                    continue
                existing = self._conn.execute(
                    "SELECT id, mentions FROM nodes WHERE name = ? AND kind = ?",
                    (name, str(node.get("kind") or "entity"))).fetchone()
                if existing is None:
                    self._conn.execute(
                        "INSERT INTO nodes (name, kind, first_seen, last_seen, mentions, source, detail)"
                        " VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (name, str(node.get("kind") or "entity"),
                         float(node.get("first_seen") or time.time()),
                         float(node.get("last_seen") or time.time()),
                         int(node.get("mentions") or 1),
                         str(node.get("source") or "")[:200],
                         str(node.get("detail") or "")[:400]))
                    added_nodes += 1
                else:
                    self._conn.execute(
                        "UPDATE nodes SET mentions = MAX(mentions, ?), last_seen = MAX(last_seen, ?)"
                        " WHERE id = ?",
                        (int(node.get("mentions") or 1),
                         float(node.get("last_seen") or time.time()), existing["id"]))
            for edge in edges:
                src, dst = str(edge.get("src") or ""), str(edge.get("dst") or "")
                if not src or not dst or src == dst:
                    continue
                existing = self._conn.execute(
                    "SELECT id FROM edges WHERE src = ? AND dst = ? AND relation = ?",
                    (src, dst, str(edge.get("relation") or "co-occurs"))).fetchone()
                if existing is None:
                    self._conn.execute(
                        "INSERT INTO edges (src, dst, relation, weight, last_seen, source)"
                        " VALUES (?, ?, ?, ?, ?, ?)",
                        (src, dst, str(edge.get("relation") or "co-occurs"),
                         int(edge.get("weight") or 1),
                         float(edge.get("last_seen") or time.time()),
                         str(edge.get("source") or "")[:200]))
                    added_edges += 1
            self._conn.commit()
            self._trim()
        return {"nodes": added_nodes, "edges": added_edges,
                "total_nodes": self.stats()["nodes"]}

    def search(self, query: str, limit: int = 20) -> List[Dict[str, Any]]:
        pattern = f"%{(query or '').strip()}%"
        with self._lock:
            rows = self._conn.execute(
                "SELECT name, kind, mentions, source, last_seen FROM nodes"
                " WHERE name LIKE ? ORDER BY mentions DESC LIMIT ?", (pattern, limit))
            return [dict(row) for row in rows]

    def neighbors(self, name: str, limit: int = 25) -> Dict[str, Any]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT src, dst, relation, weight FROM edges"
                " WHERE src = ? OR dst = ? ORDER BY weight DESC LIMIT ?",
                (name, name, limit))
            edges = [dict(row) for row in rows]
        names = {name}
        for edge in edges:
            names.add(edge["src"])
            names.add(edge["dst"])
        return {"center": name, "edges": edges, "nodes": sorted(names)}


_instance: Optional[KnowledgeGraph] = None
_instance_lock = threading.Lock()


def get_knowledge_graph() -> KnowledgeGraph:
    global _instance
    with _instance_lock:
        if _instance is None:
            _instance = KnowledgeGraph()
        return _instance

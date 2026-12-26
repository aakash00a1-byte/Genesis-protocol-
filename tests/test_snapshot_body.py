"""The graph snapshot body: a big graph must not go through argv."""

import json
import subprocess
import sys
from pathlib import Path

from scripts.make_snapshot_body import build_body


def test_a_large_graph_still_produces_a_valid_body(tmp_path):
    graph = {"nodes": [{"id": f"n{i}", "label": "x" * 200} for i in range(2000)]}
    src = tmp_path / "graph.json"
    src.write_text(json.dumps(graph))

    out = tmp_path / "body.json"
    proc = subprocess.run(
        [sys.executable, "scripts/make_snapshot_body.py", str(src), str(out)],
        capture_output=True, text=True,
    )

    assert proc.returncode == 0, proc.stderr
    body = json.loads(out.read_text())
    assert body["branch"] == "graph-snapshot"
    assert len(body["content"]) > 100_000, "the graph really is large"
    assert "sha" not in body


def test_the_existing_blob_sha_is_carried_when_given():
    body = build_body(__file__, sha="abc123")

    assert body["sha"] == "abc123"

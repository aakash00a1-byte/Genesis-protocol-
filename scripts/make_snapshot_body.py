"""Build the GitHub contents-API body for a graph snapshot.

`jq --arg c "$(base64 -w0 graph.json)"` put the whole encoded graph into one
argv entry and died with "Argument list too long" (exit 126) once the graph
passed ~250 nodes. This writes the body to a file instead.

Usage: python3 scripts/make_snapshot_body.py <graph.json> <body.json>
(the existing blob sha, when updating a file, comes from SNAPSHOT_SHA)
"""

import base64
import json
import os
import pathlib
import sys


def build_body(graph_path: str, sha: str = "", message: str = "") -> dict:
    content = base64.b64encode(pathlib.Path(graph_path).read_bytes()).decode()
    body = {
        "message": message or "chore(graph): snapshot from the live Space",
        "content": content,
        "branch": "graph-snapshot",
    }
    if sha:
        body["sha"] = sha
    return body


def main(argv: list) -> int:
    if len(argv) != 3:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    body = build_body(argv[1], os.environ.get("SNAPSHOT_SHA", ""))
    pathlib.Path(argv[2]).write_text(json.dumps(body))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

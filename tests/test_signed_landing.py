"""The harness must land its patch as a commit GitHub signs.

Observed live: the merge gate refused PR #322 with "commit abe26982b8e2 is not
signed (reason: unsigned)". The harness landed with a plain ``git commit`` and
``git push``, and this repository has no signing key, so every agent PR was
unmergeable by construction.

A commit created through GitHub's ``createCommitOnBranch`` mutation is signed by
GitHub itself, so the harness lands through the API instead of a push.
"""
from __future__ import annotations

import base64
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from genesis_protocol.evolution.signed_landing import (  # noqa: E402
    GRAPHQL_URL,
    build_file_changes,
    land_signed,
)


class _Http:
    """Records every call; answers the shapes ``land_signed`` reads."""

    def __init__(self, oid="signed0sha", ref_exists=True, graphql_errors=None):
        self.oid = oid
        self.ref_exists = ref_exists
        self.graphql_errors = graphql_errors
        self.calls = []

    def __call__(self, method, path, payload=None):
        self.calls.append((method, path, payload))
        if method == "PATCH" and not self.ref_exists:
            raise RuntimeError("HTTP 422")
        if path == GRAPHQL_URL:
            if self.graphql_errors is not None:
                return {"errors": self.graphql_errors}
            return {"data": {"createCommitOnBranch": {"commit": {"oid": self.oid}}}}
        return {"ok": True}


def test_contents_are_base64_and_deletions_are_listed():
    changes = build_file_changes({"a.py": b"x = 1\n"}, ["gone.py"])

    assert changes["additions"] == [
        {"path": "a.py", "contents": base64.b64encode(b"x = 1\n").decode("ascii")}
    ]
    assert changes["deletions"] == [{"path": "gone.py"}]


def test_the_commit_lands_on_the_base_sha_and_returns_its_oid():
    http = _Http(oid="signed0sha")

    oid = land_signed(
        repo="o/r",
        branch="agent/x",
        base_sha="basesha",
        headline="chore(agent): do a thing",
        additions={"a.py": b"1"},
        http=http,
    )

    assert oid == "signed0sha"
    methods = [(m, p) for m, p, _ in http.calls]
    assert methods[0] == ("PATCH", "/repos/o/r/git/refs/heads/agent/x")
    assert methods[1] == ("POST", GRAPHQL_URL)
    variables = http.calls[1][2]["variables"]["input"]
    assert variables["expectedHeadOid"] == "basesha"
    assert variables["branch"]["branchName"] == "agent/x"
    assert variables["fileChanges"]["additions"][0]["path"] == "a.py"


def test_a_missing_branch_ref_is_created():
    http = _Http(ref_exists=False)

    land_signed(
        repo="o/r",
        branch="agent/x",
        base_sha="basesha",
        headline="h",
        additions={"a.py": b"1"},
        http=http,
    )

    methods = [(m, p) for m, p, _ in http.calls]
    assert methods[:2] == [
        ("PATCH", "/repos/o/r/git/refs/heads/agent/x"),
        ("POST", "/repos/o/r/git/refs"),
    ]
    assert http.calls[1][2]["ref"] == "refs/heads/agent/x"


def test_a_refused_mutation_raises_instead_of_returning_a_sha():
    http = _Http(graphql_errors=[{"message": "Branch not found"}])

    with pytest.raises(RuntimeError, match="createCommitOnBranch refused"):
        land_signed(
            repo="o/r",
            branch="agent/x",
            base_sha="basesha",
            headline="h",
            additions={"a.py": b"1"},
            http=http,
        )


def test_nothing_to_land_is_refused_before_any_call():
    http = _Http()

    with pytest.raises(ValueError, match="no file changes"):
        land_signed(
            repo="o/r",
            branch="agent/x",
            base_sha="basesha",
            headline="h",
            additions={},
            http=http,
        )

    assert http.calls == []

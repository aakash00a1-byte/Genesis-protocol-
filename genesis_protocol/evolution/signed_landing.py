"""Land a branch as one GitHub-signed commit, so the merge gate can accept it.

The merge gate refuses a head that GitHub reports as unsigned, and the harness
landed its patches with a plain ``git commit`` + ``git push``, which GitHub
never signs. Every agent PR was therefore unmergeable: the gate asked for a
signature no key could produce, because the repository has no signing key.

A commit created through GitHub's ``createCommitOnBranch`` mutation *is* signed
by GitHub (``verification.verified == true``), the same mechanism the web editor
uses. So the harness lands its patch through that mutation instead of a push.

The tree comes from the caller (a patch already applied to a checkout of the
base branch); this module only turns it into the mutation payload and moves the
branch ref. It never writes to the working tree.
"""

from __future__ import annotations

import base64
from collections.abc import Callable
from typing import Any

GRAPHQL_URL = "https://api.github.com/graphql"

MUTATION = (
    "mutation($input: CreateCommitOnBranchInput!) {"
    " createCommitOnBranch(input: $input) { commit { oid } } }"
)

HttpFn = Callable[[str, str, dict | None], Any]


def blob_change(path: str, data: bytes) -> dict[str, str]:
    """One addition in the shape ``createCommitOnBranch`` expects."""
    return {"path": path, "contents": base64.b64encode(data).decode("ascii")}


def build_file_changes(
    additions: dict[str, bytes] | list[tuple[str, bytes]],
    deletions: list[str] | None = None,
) -> dict[str, list[dict[str, str]]]:
    """The ``fileChanges`` input. Paths keep the order the caller gave."""
    items = additions.items() if isinstance(additions, dict) else additions
    return {
        "additions": [blob_change(path, data) for path, data in items],
        "deletions": [{"path": path} for path in (deletions or [])],
    }


def build_input(
    *,
    repo: str,
    branch: str,
    base_sha: str,
    headline: str,
    body: str = "",
    file_changes: dict[str, list[dict[str, str]]],
) -> dict[str, Any]:
    return {
        "branch": {"repositoryNameWithOwner": repo, "branchName": branch},
        "message": {"headline": headline, "body": body},
        "fileChanges": file_changes,
        "expectedHeadOid": base_sha,
    }


def point_ref_at(repo: str, branch: str, sha: str, http: HttpFn) -> None:
    """Force ``refs/heads/<branch>`` to ``sha``; create it when missing."""
    payload = {"sha": sha, "force": True}
    try:
        http("PATCH", f"/repos/{repo}/git/refs/heads/{branch}", payload)
    except Exception:  # noqa: BLE001 - a missing ref is the expected failure
        http("POST", f"/repos/{repo}/git/refs", {"ref": f"refs/heads/{branch}", "sha": sha})


def land_signed(
    *,
    repo: str,
    branch: str,
    base_sha: str,
    headline: str,
    body: str = "",
    additions: dict[str, bytes] | list[tuple[str, bytes]],
    deletions: list[str] | None = None,
    http: HttpFn,
) -> str:
    """Commit the changes onto ``base_sha`` as one signed commit; return its sha.

    ``http(method, path_or_url, payload)`` returns parsed JSON and raises on a
    non-2xx answer, matching the harness's own GitHub helper.
    """
    if not base_sha:
        raise ValueError("base_sha is required")
    if not (additions or deletions):
        raise ValueError("no file changes to land")

    # createCommitOnBranch needs an existing branch whose head is expectedHeadOid.
    point_ref_at(repo, branch, base_sha, http)

    answer = http(
        "POST",
        GRAPHQL_URL,
        {
            "query": MUTATION,
            "variables": {
                "input": build_input(
                    repo=repo,
                    branch=branch,
                    base_sha=base_sha,
                    headline=headline,
                    body=body,
                    file_changes=build_file_changes(additions, deletions),
                )
            },
        },
    )
    if isinstance(answer, dict) and answer.get("errors"):
        raise RuntimeError(f"createCommitOnBranch refused: {answer['errors']}")
    try:
        return answer["data"]["createCommitOnBranch"]["commit"]["oid"]
    except (KeyError, TypeError) as exc:
        raise RuntimeError(f"createCommitOnBranch returned no commit: {answer}") from exc

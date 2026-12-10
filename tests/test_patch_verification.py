"""Tests for the independent patch-verification gate.

The gate sits between the OpenHands sandbox and the push. These tests cover the
two things that matter: a patch that should be refused is refused (fail-closed),
and a patch that should be accepted is accepted with its evidence recorded.

They run against a real temporary git repository and the real kernel
``AcceptanceGate`` / ``IndependentVerifier``, so the code path under test is the
one that ships. No network is touched.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from patch_verification import (  # noqa: E402
    check_path_policy,
    create_scratch_worktree,
    parse_patch_paths,
    remove_scratch_worktree,
    verify_patch,
)


def _patch(path: str, body: str = "x = 1") -> str:
    return (
        f"diff --git a/{path} b/{path}\n"
        f"new file mode 100644\nindex 0000000..1111111\n"
        f"--- /dev/null\n+++ b/{path}\n@@ -0,0 +1 @@\n+{body}\n"
    )


def _git(*args, cwd):
    return subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=True
    )


@pytest.fixture()
def repo(tmp_path):
    """A real git repo with one commit on branch ``main``."""
    root = tmp_path / "repo"
    root.mkdir()
    _git("init", "-q", "-b", "main", cwd=str(root))
    _git("config", "user.email", "t@example.com", cwd=str(root))
    _git("config", "user.name", "t", cwd=str(root))
    (root / "README.md").write_text("hello\n")
    _git("add", "-A", cwd=str(root))
    _git("commit", "-qm", "init", cwd=str(root))
    return root


# ------------------------------------------------------------------
# Path policy — pure functions
# ------------------------------------------------------------------
def test_path_policy_flags_protected_paths() -> None:
    for bad in (
        ".github/workflows/ci.yml",
        "scripts/self_improve.py",
        "scripts/patch_verification.py",
        "scripts/hf_deploy.sh",
        "genesis_protocol/updates/github_prs.py",
    ):
        assert check_path_policy([bad]) == [bad], bad


def test_path_policy_allows_ordinary_paths() -> None:
    assert check_path_policy(
        ["genesis_protocol/foo.py", "tests/test_x.py", "README.md"]
    ) == []


def test_parse_patch_paths_reads_the_diff() -> None:
    patch = _patch("genesis_protocol/a.py") + _patch("tests/test_a.py")
    assert parse_patch_paths(patch) == ["genesis_protocol/a.py", "tests/test_a.py"]


# ------------------------------------------------------------------
# Scratch worktree — real git
# ------------------------------------------------------------------
def test_scratch_worktree_is_isolated_and_removable(repo) -> None:
    wt = create_scratch_worktree("main", str(repo))
    try:
        assert (Path(wt) / "README.md").exists()
        assert not (Path(wt) / "brand_new.py").exists()
    finally:
        remove_scratch_worktree(wt, str(repo))
    assert not Path(wt).exists()


# ------------------------------------------------------------------
# Fail-closed: refuse what must not ship
# ------------------------------------------------------------------
def test_empty_patch_is_refused(repo) -> None:
    result = verify_patch("", repo_root=str(repo), base_ref="main", require_tests=False)
    assert result.accepted is False
    assert "empty patch" in result.reasons


def test_patch_touching_protected_path_is_refused(repo) -> None:
    result = verify_patch(
        _patch(".github/workflows/evil.yml"),
        repo_root=str(repo),
        base_ref="main",
        require_tests=False,
    )
    assert result.accepted is False
    assert result.path_violations == [".github/workflows/evil.yml"]


def test_patch_introducing_a_secret_is_refused(repo) -> None:
    secret = "ghp_" + "a" * 36
    result = verify_patch(
        _patch("genesis_protocol/leak.py", f'TOKEN = "{secret}"'),
        repo_root=str(repo),
        base_ref="main",
        require_tests=False,
    )
    assert result.accepted is False
    assert result.secret_findings == ["genesis_protocol/leak.py"]


def test_patch_editing_a_file_that_already_mentions_a_secret_is_allowed(repo) -> None:
    """Only what a patch *adds* is scanned.

    A file may legitimately document a token-shaped string (``HF_TOKEN=hf_...``).
    Scanning the whole post-patch file made every such file unpatchedable: 134 of
    1023 tracked files already matched the redactor, so no tests ever ran on a
    patch touching one. This is the regression that stalled the loop.
    """
    _git("config", "user.email", "t@example.com", cwd=str(repo))
    (repo / "docs.md").write_text("Deploy with `HF_TOKEN=hf_... bash x.sh`.\n")
    _git("add", "-A", cwd=str(repo))
    _git("commit", "-qm", "doc with token-shaped example", cwd=str(repo))

    patch = (
        "diff --git a/docs.md b/docs.md\n"
        "--- a/docs.md\n"
        "+++ b/docs.md\n"
        "@@ -1 +1,2 @@\n"
        " Deploy with `HF_TOKEN=hf_... bash x.sh`.\n"
        "+See the runbook for details.\n"
    )
    result = verify_patch(
        patch, repo_root=str(repo), base_ref="main", require_tests=False
    )
    assert result.accepted is True, result.reasons
    assert result.secret_findings == []


def test_patch_adding_a_secret_to_such_a_file_is_still_refused(repo) -> None:
    """The added-lines rule must not weaken detection of a *new* secret."""
    _git("config", "user.email", "t@example.com", cwd=str(repo))
    (repo / "docs.md").write_text("Deploy with `HF_TOKEN=hf_... bash x.sh`.\n")
    _git("add", "-A", cwd=str(repo))
    _git("commit", "-qm", "doc with token-shaped example", cwd=str(repo))

    secret = "ghp_" + "b" * 36
    patch = (
        "diff --git a/docs.md b/docs.md\n"
        "--- a/docs.md\n"
        "+++ b/docs.md\n"
        "@@ -1 +1,2 @@\n"
        " Deploy with `HF_TOKEN=hf_... bash x.sh`.\n"
        f'+TOKEN = "{secret}"\n'
    )
    result = verify_patch(
        patch, repo_root=str(repo), base_ref="main", require_tests=False
    )
    assert result.accepted is False
    assert result.secret_findings == ["docs.md"]


def test_ordinary_test_fixtures_are_not_treated_as_secrets(repo) -> None:
    """A regression test that stubs a secret must be patchable.

    Run #95 added ``tests/test_web_briefing.py`` and the gate refused it:
    ``secret detected in: tests/test_web_briefing.py``. The cause was using the
    log ``Redactor`` as a leak detector — it matches ``{"api_key": "test-key"}``,
    ``Bearer test-token`` and ``?token=abc123`` by design, because over-matching
    is correct when scrubbing logs. As a leak detector that over-match blocks
    ordinary work.
    """
    _git("config", "user.email", "t@example.com", cwd=str(repo))
    (repo / "tests").mkdir(exist_ok=True)
    (repo / "tests" / "test_probe.py").write_text("def test_placeholder():\n    pass\n")
    _git("add", "-A", cwd=str(repo))
    _git("commit", "-qm", "seed test", cwd=str(repo))

    body = (
        '+    monkeypatch.setenv("WEB_SECRET_KEY", "test-secret")\n'
        '+    payload = {"api_key": "test-key-123"}\n'
        '+    headers = {"Authorization": "Bearer test-token-12345"}\n'
        '+    url = "/webhook?token=abcdef123456"\n'
    )
    patch = (
        "diff --git a/tests/test_probe.py b/tests/test_probe.py\n"
        "--- a/tests/test_probe.py\n"
        "+++ b/tests/test_probe.py\n"
        "@@ -1,2 +1,6 @@\n"
        " def test_placeholder():\n"
        "     pass\n"
        + body
    )
    result = verify_patch(
        patch, repo_root=str(repo), base_ref="main", require_tests=False
    )
    assert result.accepted is True, result.reasons
    assert result.secret_findings == []


def test_real_credential_shapes_are_still_refused(repo) -> None:
    """High precision must not become no detection."""
    for literal in (
        "ghp_" + "a" * 36,
        "sk-oh-" + "Z" * 32,
        "hf_" + "q" * 34,
        "AKIA" + "Q" * 16,
        "AIza" + "z" * 35,
    ):
        result = verify_patch(
            _patch("genesis_protocol/leak.py", f'TOKEN = "{literal}"'),
            repo_root=str(repo),
            base_ref="main",
            require_tests=False,
        )
        assert result.accepted is False, literal
        assert result.secret_findings == ["genesis_protocol/leak.py"], literal


def test_pem_private_key_is_refused(repo) -> None:
    result = verify_patch(
        _patch("genesis_protocol/key.pem", "-----BEGIN RSA PRIVATE KEY-----"),
        repo_root=str(repo),
        base_ref="main",
        require_tests=False,
    )
    assert result.accepted is False
    assert result.secret_findings == ["genesis_protocol/key.pem"]


def test_required_tests_without_a_runner_is_refused(repo) -> None:
    result = verify_patch(
        _patch("genesis_protocol/ok.py"),
        repo_root=str(repo),
        base_ref="main",
        test_command=None,
        require_tests=True,
    )
    assert result.accepted is False


def test_failing_test_is_refused(repo) -> None:
    patch = _patch("tests/test_probe.py", "def test_fails():\n    assert False")
    result = verify_patch(
        patch,
        repo_root=str(repo),
        base_ref="main",
        test_command='python3 -c "raise SystemExit(1)"',
        require_tests=True,
    )
    assert result.accepted is False
    assert result.tests_run is True
    assert result.tests_passed is False


def test_patch_that_does_not_apply_is_refused(repo) -> None:
    bogus = (
        "diff --git a/nope.txt b/nope.txt\n"
        "--- a/nope.txt\n+++ b/nope.txt\n@@ -1 +1 @@\n-was\n+now\n"
    )
    result = verify_patch(
        bogus, repo_root=str(repo), base_ref="main", require_tests=False
    )
    assert result.accepted is False
    assert any("did not apply" in r for r in result.reasons)


# ------------------------------------------------------------------
# Happy path: accept and record evidence
# ------------------------------------------------------------------
def test_clean_patch_with_passing_tests_is_accepted(repo) -> None:
    result = verify_patch(
        _patch("genesis_protocol/new_module.py", "VALUE = 42"),
        repo_root=str(repo),
        base_ref="main",
        test_command='python3 -c "raise SystemExit(0)"',
        require_tests=True,
    )
    assert result.accepted is True, result.reasons
    assert result.tests_run is True and result.tests_passed is True
    assert result.verifier_passed is True
    assert result.changed_paths == ["genesis_protocol/new_module.py"]


def test_evidence_block_records_the_verdict(repo) -> None:
    result = verify_patch(
        _patch("genesis_protocol/new_module.py", "VALUE = 42"),
        repo_root=str(repo),
        base_ref="main",
        test_command='python3 -c "raise SystemExit(0)"',
        require_tests=True,
    )
    block = result.evidence_block()
    assert "Independent verification" in block
    assert result.patch_sha in block
    assert "secret scan: pass" in block
    assert "tests re-run: passed" in block


def test_landed_sha_is_bound_into_the_evidence(repo) -> None:
    result = verify_patch(
        _patch("genesis_protocol/new_module.py", "VALUE = 42"),
        repo_root=str(repo),
        base_ref="main",
        test_command='python3 -c "raise SystemExit(0)"',
        require_tests=True,
    )
    result.landed_sha = "deadbeefcafe"
    assert "landed commit: `deadbeefcafe`" in result.evidence_block()


# ------------------------------------------------------------------
# A patch cut from an older main still lands
# ------------------------------------------------------------------
def _stale_context_patch(repo, *, conflict: bool = False) -> tuple[str, str]:
    """Cut a patch, then move main's context so a plain apply cannot match.

    This is the real failure mode: the agent works for half an hour while other
    merges reach main, so the hunk's context lines are no longer where the patch
    says they are even though the change itself is fine.
    """
    target = repo / "genesis_protocol" / "sample.py"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("a1\na2\na3\na4\na5\n")
    _git("add", "-A", cwd=str(repo))
    _git("commit", "-qm", "add sample", cwd=str(repo))

    target.write_text("a1\na2\na3\na4\na55\n")
    patch = subprocess.run(
        ["git", "diff", "-U3", "--", "genesis_protocol/sample.py"],
        cwd=str(repo), capture_output=True, text=True, check=True,
    ).stdout
    _git("checkout", "--", "genesis_protocol/sample.py", cwd=str(repo))

    if conflict:
        # Both sides rewrite the same line: no merge can be clean.
        target.write_text("a1\na2\na3\na4\na555\n")
    else:
        # A new line inside the hunk's context window breaks the match.
        target.write_text("a1\na2\nINSERTED\na3\na4\na5\n")
    _git("add", "-A", cwd=str(repo))
    _git("commit", "-qm", "move context", cwd=str(repo))
    return patch, str(target)


def test_patch_cut_from_an_older_main_applies_via_three_way(repo) -> None:
    from patch_verification import apply_patch

    patch, target = _stale_context_patch(repo)
    ok, detail = apply_patch(str(repo), patch)
    assert ok is True, detail
    assert detail == "git apply --3way", detail
    text = Path(target).read_text()
    assert "a55" in text and "INSERTED" in text


def test_a_genuinely_conflicting_patch_is_still_refused(repo) -> None:
    from patch_verification import apply_patch

    patch, _ = _stale_context_patch(repo, conflict=True)
    ok, detail = apply_patch(str(repo), patch)
    assert ok is False
    assert "3way" in detail


def test_patch_with_a_trailing_blank_line_still_applies(repo) -> None:
    from patch_verification import apply_patch, normalise_patch

    patch, _ = _stale_context_patch(repo)
    noisy = patch + "\n\n\n"
    cleaned = normalise_patch(noisy)
    assert not cleaned.endswith("\n\n")
    ok, detail = apply_patch(str(repo), noisy)
    assert ok is True, detail


def test_verify_patch_accepts_a_stale_context_patch(repo) -> None:
    patch, _ = _stale_context_patch(repo)
    result = verify_patch(patch, repo_root=str(repo), base_ref="main", require_tests=False)
    assert result.accepted is True, result.reasons

"""Tests for the human-approved update pipeline.

Covers the command grammar, token resolution, and the GitHub PR transport
against a fake HTTP layer (no network). The central invariant: nothing is
merged without an explicit approve, and only agent branches are approvable.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from genesis_protocol.updates import (
    Update,
    WorkOrder,
    handle_command,
    is_tasks_command,
    parse_command,
    parse_work_order,
    render_list,
    render_work_orders,
    resolve,
    resolve_order,
)
from genesis_protocol.updates.github_prs import GitHubPRTransport


# ------------------------------------------------------------------
# Command grammar
# ------------------------------------------------------------------
def test_parse_recognised_commands() -> None:
    assert parse_command("/approve 3") == ("approve", "3")
    assert parse_command("/reject upd-abc why not") == ("reject", "upd-abc why not")
    assert parse_command("/updates") == ("updates", "")
    assert parse_command("  /LIST  ") == ("list", "")


def test_parse_ignores_ordinary_text() -> None:
    assert parse_command("hello there") is None
    assert parse_command("/ask what is up") is None
    assert parse_command("") is None
    assert parse_command(None) is None  # type: ignore[arg-type]


def test_resolve_by_number_id_and_prefix() -> None:
    items = [Update(id="101", title="a"), Update(id="202", title="b")]
    assert resolve(items, "1").id == "101"
    assert resolve(items, "2").id == "202"
    assert resolve(items, "101").id == "101"
    assert resolve(items, "9") is None
    assert resolve(items, "2") is not None


def test_resolve_ambiguous_prefix_is_none() -> None:
    items = [Update(id="abc1", title="a"), Update(id="abc2", title="b")]
    assert resolve(items, "abc") is None


# ------------------------------------------------------------------
# A fake transport drives the command layer
# ------------------------------------------------------------------
class FakeTransport:
    def __init__(self, items=None) -> None:
        self.items = items or []
        self.approved: list[str] = []
        self.rejected: list[str] = []

    def list_open(self):
        return self.items

    def approve(self, token, reason=""):
        item = resolve(self.items, token)
        if item is None:
            return f"Update '{token}' nahi mila (ya already decided)."
        self.approved.append(item.id)
        self.items = [i for i in self.items if i.id != item.id]
        return f"✅ Approved & merged: {item.title}"

    def reject(self, token, reason=""):
        item = resolve(self.items, token)
        if item is None:
            return f"Update '{token}' nahi mila (ya already decided)."
        self.rejected.append(item.id)
        self.items = [i for i in self.items if i.id != item.id]
        return f"❌ Rejected & closed: {item.title}"

    def status(self, token):
        item = resolve(self.items, token)
        return f"#{item.id}" if item else f"Update '{token}' nahi mila."


def test_handle_command_approve_and_reject() -> None:
    transport = FakeTransport([Update(id="7", title="fix relay")])
    assert "Approved" in handle_command("/approve 1", transport)
    assert transport.approved == ["7"]
    # A second approve finds nothing.
    assert "nahi mila" in handle_command("/approve 1", transport)

    transport = FakeTransport([Update(id="8", title="fix web")])
    assert "Rejected" in handle_command("/reject 8", transport)
    assert transport.rejected == ["8"]


def test_bare_approve_with_several_pending_asks_instead_of_guessing() -> None:
    """Tapping the command in a notification sends only ``/approve``.

    With more than one update pending that is ambiguous — merging "the newest"
    could land the wrong one (this is exactly how #18 got merged when #17 was
    tapped). It must list the options instead.
    """
    transport = FakeTransport([Update(id="14", title="older"), Update(id="17", title="newest")])
    reply = handle_command("/approve", transport)
    assert transport.approved == []
    assert "kaunsa" in reply
    assert "17" in reply and "14" in reply


def test_bare_approve_with_one_pending_lands_it() -> None:
    transport = FakeTransport([Update(id="17", title="only one")])
    reply = handle_command("/approve", transport)
    assert transport.approved == ["17"]
    assert "17" in reply


def test_bare_approve_with_nothing_pending_is_honest() -> None:
    transport = FakeTransport([])
    assert "Koi pending update nahi hai" in handle_command("/approve", transport)


def test_bare_reject_with_several_pending_asks_instead_of_guessing() -> None:
    transport = FakeTransport([Update(id="14", title="older"), Update(id="17", title="newest")])
    reply = handle_command("/reject", transport)
    assert transport.rejected == []
    assert "kaunsa" in reply



def test_handle_command_list_and_help() -> None:
    transport = FakeTransport([])
    assert handle_command("/updates", transport) == "Koi pending update nahi hai."
    assert "commands" in (handle_command("/help", transport) or "").lower()


def test_handle_command_returns_none_for_other_text() -> None:
    assert handle_command("just chatting", FakeTransport([])) is None


def test_handle_command_reports_action_errors() -> None:
    class Boom(FakeTransport):
        def approve(self, token, reason=""):
            raise RuntimeError("merge blocked by branch protection")

    reply = handle_command("/approve 1", Boom([Update(id="1", title="x")]))
    assert "merge blocked" in reply


def test_render_list_shows_numbered_ids() -> None:
    text = render_list([Update(id="101", title="a"), Update(id="102", title="b")])
    assert "1. #101" in text and "2. #102" in text


# ------------------------------------------------------------------
# GitHub PR transport (fake HTTP, no network)
# ------------------------------------------------------------------
def _pr(number, title, branch="agent/self-improve-x", url=None, sha="abc1234def",
        body=None):
    return {
        "number": number,
        "title": title,
        "head": {"ref": branch, "sha": sha},
        "html_url": url or f"https://github.com/o/r/pull/{number}",
        "body": body if body is not None else f"- landed commit: `{sha}`\n",
    }


def _green_checks(method, url, payload):
    """Fake check-runs endpoint: every required job green for any commit."""
    return {
        "check_runs": [
            {"name": "lint", "conclusion": "success"},
            {"name": "test", "conclusion": "success"},
        ]
    }


def _signed_http(inner):
    """Wrap a fake http so the signature endpoints answer 'signed & verified'.

    The merge gate now asks for the PR's commits and each commit's verification
    verdict. Fakes that only model checks/pulls would otherwise look like an
    unreadable verdict, which the gate (correctly) treats as a refusal.
    """

    def http(method, url, payload):
        if method == "GET":
            if re.search(r"/pulls/\d+/commits", url):
                return [{"sha": "abc1234def"}]
            if "/commits/" in url and not url.endswith("/check-runs"):
                sha = url.rsplit("/", 1)[-1]
                return {
                    "sha": sha,
                    "commit": {
                        "verification": {
                            "verified": True,
                            "reason": "valid",
                            "signature_type": "ssh",
                        }
                    },
                }
        return inner(method, url, payload)

    return http


def test_transport_lists_only_agent_branches() -> None:
    calls = []

    def http(method, url, payload):
        calls.append((method, url, payload))
        return [_pr(1, "agent work"), _pr(2, "human work", branch="feature/human")]

    transport = GitHubPRTransport("o/r", "tok", http=_signed_http(http))
    items = transport.list_open()
    assert [i.id for i in items] == ["1"]


def test_transport_approve_merges_squash() -> None:
    calls = []

    def http(method, url, payload):
        calls.append((method, url, payload))
        if "/check-runs" in url:
            return _green_checks(method, url, payload)
        if method == "GET":
            return [_pr(5, "improve docs")]
        return {"merged": True, "sha": "abc123"}

    transport = GitHubPRTransport("o/r", "tok", http=_signed_http(http))
    reply = transport.approve("1")
    assert "Approved & merged" in reply
    merge = [c for c in calls if c[0] == "PUT"][0]
    assert merge[2]["merge_method"] == "squash"
    assert "/pulls/5/merge" in merge[1]


def test_transport_approve_reports_merge_failure() -> None:
    def http(method, url, payload):
        if "/check-runs" in url:
            return _green_checks(method, url, payload)
        if method == "GET":
            return [_pr(5, "improve docs")]
        return {"merged": False, "message": "Pull Request is not mergeable"}

    transport = GitHubPRTransport("o/r", "tok", http=_signed_http(http))
    assert "not mergeable" in transport.approve("5")


def test_transport_calls_on_merged_after_success() -> None:
    merged: list[str] = []

    def http(method, url, payload):
        if "/check-runs" in url:
            return _green_checks(method, url, payload)
        if method == "GET":
            return [_pr(6, "ship it")]
        return {"merged": True, "sha": "deadbeef"}

    transport = GitHubPRTransport(
        "o/r", "tok", http=_signed_http(http), on_merged=lambda item: merged.append(item.id)
    )
    transport.approve("6")
    assert merged == ["6"]


def test_transport_on_merged_not_called_when_merge_fails() -> None:
    merged: list[str] = []

    def http(method, url, payload):
        if "/check-runs" in url:
            return _green_checks(method, url, payload)
        if method == "GET":
            return [_pr(6, "ship it")]
        return {"merged": False}

    transport = GitHubPRTransport(
        "o/r", "tok", http=_signed_http(http), on_merged=lambda item: merged.append(item.id)
    )
    transport.approve("6")
    assert merged == []


# ------------------------------------------------------------------
# Merge gate: refuse an unverified head (B2)
# ------------------------------------------------------------------
def test_approve_refuses_when_checks_are_red() -> None:
    def http(method, url, payload):
        if "/check-runs" in url:
            return {"check_runs": [{"name": "CI/CD", "conclusion": "failure"}]}
        return [_pr(5, "improve docs")]

    transport = GitHubPRTransport("o/r", "tok", http=_signed_http(http))
    reply = transport.approve("5")
    assert "merge blocked" in reply and "CI/CD" in reply


def test_approve_refuses_when_evidence_sha_differs_from_head() -> None:
    def http(method, url, payload):
        if "/check-runs" in url:
            return _green_checks(method, url, payload)
        return [_pr(5, "improve docs", sha="aaaaaaaabbbb", body="- landed commit: `ccccccccdddd`\n")]

    transport = GitHubPRTransport("o/r", "tok", http=_signed_http(http))
    reply = transport.approve("5")
    assert "merge blocked" in reply and "evidence bound to" in reply


def test_approve_refuses_when_pr_body_has_no_evidence() -> None:
    def http(method, url, payload):
        if "/check-runs" in url:
            return _green_checks(method, url, payload)
        return [_pr(5, "improve docs", body="no evidence here")]

    transport = GitHubPRTransport("o/r", "tok", http=_signed_http(http))
    reply = transport.approve("5")
    assert "merge blocked" in reply and "no verification evidence" in reply


def test_approve_refuses_when_no_checks_reported() -> None:
    def http(method, url, payload):
        if "/check-runs" in url:
            return {"check_runs": []}
        return [_pr(5, "improve docs")]

    transport = GitHubPRTransport("o/r", "tok", http=_signed_http(http))
    reply = transport.approve("5")
    assert "merge blocked" in reply and "no check-runs" in reply


def test_approve_refuses_when_check_runs_unreadable() -> None:
    """A token without `checks: read` gets a 403. That must block, not crash.

    Regression: the gate read check-runs unconditionally, so the 403 escaped
    as a raw RuntimeError. The owner saw a scary "HTTP 403" instead of a clear
    reason, and no approval could ever succeed.
    """

    def http(method, url, payload):
        if "/check-runs" in url:
            raise RuntimeError("GET .../check-runs -> HTTP 403: not accessible")
        if "/actions/runs" in url:
            raise RuntimeError("GET .../actions/runs -> HTTP 403: not accessible")
        return [_pr(5, "improve docs")]

    transport = GitHubPRTransport("o/r", "tok", http=_signed_http(http))
    reply = transport.approve("5")
    assert "merge blocked" in reply and "checks: read" in reply


def test_approve_falls_back_to_actions_runs() -> None:
    """A fine-grained PAT can read Actions but not Checks. The gate must still work.

    The check-runs endpoint 403s, so the gate reads the commit's workflow runs
    instead and merges when they are green.
    """

    def http(method, url, payload):
        if "/check-runs" in url:
            raise RuntimeError("GET .../check-runs -> HTTP 403: not accessible")
        if "/actions/runs" in url:
            return {
                "workflow_runs": [
                    {"name": "lint", "conclusion": "success"},
                    {"name": "test", "conclusion": "success"},
                ]
            }
        if method == "GET":
            return [_pr(5, "improve docs")]
        return {"merged": True, "sha": "abc123"}

    transport = GitHubPRTransport("o/r", "tok", http=_signed_http(http))
    assert "Approved & merged" in transport.approve("5")


def test_approve_fallback_blocks_a_failing_run() -> None:
    def http(method, url, payload):
        if "/check-runs" in url:
            raise RuntimeError("GET .../check-runs -> HTTP 403: not accessible")
        if "/actions/runs" in url:
            return {"workflow_runs": [{"name": "CI/CD", "conclusion": "failure"}]}
        return [_pr(5, "improve docs")]

    transport = GitHubPRTransport("o/r", "tok", http=_signed_http(http))
    reply = transport.approve("5")
    assert "merge blocked" in reply and "CI/CD" in reply


def test_approve_fallback_blocks_a_run_still_in_progress() -> None:
    """An unfinished run has no conclusion. The gate must wait, not merge."""

    def http(method, url, payload):
        if "/check-runs" in url:
            raise RuntimeError("GET .../check-runs -> HTTP 403: not accessible")
        if "/actions/runs" in url:
            return {
                "workflow_runs": [
                    {"name": "CI/CD", "status": "in_progress", "conclusion": None}
                ]
            }
        return [_pr(5, "improve docs")]

    transport = GitHubPRTransport("o/r", "tok", http=_signed_http(http))
    reply = transport.approve("5")
    assert "merge blocked" in reply and "CI/CD" in reply


def test_approve_with_gate_disabled_merges() -> None:
    """The opt-out is test-only: it needs the explicit ``allow_unverified`` hook."""
    calls = []

    def http(method, url, payload):
        calls.append((method, url))
        if method == "GET":
            return [_pr(5, "improve docs")]
        return {"merged": True, "sha": "abc123"}

    transport = GitHubPRTransport(
        "o/r", "tok", http=_signed_http(http), require_checks=False, allow_unverified=True
    )
    assert "Approved & merged" in transport.approve("5")
    # With the gate off, check-runs are never queried.
    assert not any("/check-runs" in url for _, url in calls)


def test_gate_flag_without_the_test_hook_is_refused() -> None:
    with pytest.raises(ValueError, match="cannot be disabled"):
        GitHubPRTransport("o/r", "tok", http=_green_checks, require_checks=False)


def test_transport_reject_closes_pr() -> None:
    calls = []

    def http(method, url, payload):
        calls.append((method, url, payload))
        if method == "GET":
            return [_pr(9, "bad idea")]
        return {}

    transport = GitHubPRTransport("o/r", "tok", http=_signed_http(http))
    reply = transport.reject("9", "not needed")
    assert "Rejected" in reply
    patch = [c for c in calls if c[0] == "PATCH"][0]
    assert patch[2]["state"] == "closed"


def test_transport_approve_unknown_token() -> None:
    transport = GitHubPRTransport("o/r", "tok", http=lambda *a: [])
    assert "nahi mila" in transport.approve("99")


def test_leaf_import_does_not_load_the_whole_app() -> None:
    """Importing the update pipeline must stay stdlib-only.

    The self-improvement harness runs with nothing but the standard library;
    an eager ``genesis_protocol/__init__`` once pulled in python-dotenv through
    ``config`` and broke every /approve with an ImportError.
    """
    import subprocess

    root = str(Path(__file__).resolve().parent.parent)
    code = (
        f"import sys; sys.path.insert(0, r'{root}');"
        "import genesis_protocol.updates;"
        "print('dotenv' in sys.modules or 'genesis_protocol.config' in sys.modules)"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=30
    )
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "False", out.stdout


# ------------------------------------------------------------------
# Work orders: the owner gives one order, Genesis does the work
# ------------------------------------------------------------------
def test_parse_work_order_do_and_cancel() -> None:
    assert parse_work_order("/do fix the login bug") == ("do", "fix the login bug")
    assert parse_work_order("/cancel 3") == ("cancel", "3")
    # /do is not an approval command.
    assert parse_command("/do fix it") is None


def test_parse_work_order_ignores_other_commands() -> None:
    assert parse_work_order("/approve 17") is None
    assert parse_work_order("hello") is None
    assert parse_work_order("") is None


def test_is_tasks_command() -> None:
    assert is_tasks_command("/tasks")
    assert is_tasks_command("/TASKS")
    assert not is_tasks_command("/task")  # not a real command
    assert not is_tasks_command("tasks")


def test_render_work_orders_states() -> None:
    # The empty state must still say how to order. A slash is no longer
    # required, so the check is on the guidance rather than on "/do".
    empty = render_work_orders([])
    assert "order" in empty.lower() and "bata" in empty.lower(), empty
    orders = [
        WorkOrder(id="1", instruction="fix bug", state="queued"),
        WorkOrder(id="2", instruction="add tests", state="done", pr="http://x/2"),
    ]
    text = render_work_orders(orders)
    assert "#1" in text and "queued" in text
    assert "http://x/2" in text


def test_resolve_order_by_index_id_and_prefix() -> None:
    orders = [WorkOrder(id="100", instruction="a"), WorkOrder(id="200", instruction="b")]
    assert resolve_order(orders, "1").id == "100"
    assert resolve_order(orders, "200").id == "200"
    assert resolve_order(orders, "2").id == "200"
    assert resolve_order(orders, "") is None


def test_work_order_import_stays_stdlib_only() -> None:
    """The runner imports work orders with nothing but the standard library."""
    import subprocess

    root = str(Path(__file__).resolve().parent.parent)
    code = (
        f"import sys; sys.path.insert(0, r'{root}');"
        "from genesis_protocol.updates import parse_work_order, WorkOrder;"
        "print(parse_work_order('/do x'))"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=30
    )
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "('do', 'x')"


# ------------------------------------------------------------------
# Merge gate: fail-closed on non-evidence (review 3)
# ------------------------------------------------------------------
def _approve_with(checks):
    """Run /approve against a fixed check-run payload, return the reply."""
    merged = []

    def http(method, url, payload):
        if "/check-runs" in url:
            return {"check_runs": checks}
        if "/actions/runs" in url:
            return {"workflow_runs": []}
        if "/merge" in url:
            merged.append(True)
            return {"merged": True, "sha": "abc123"}
        return [_pr(5, "improve docs")]

    reply = GitHubPRTransport("o/r", "tok", http=_signed_http(http)).approve("5")
    return reply, bool(merged)


def test_a_single_skipped_check_cannot_merge() -> None:
    """A skipped job verified nothing. Merging on it would push untested code
    to main, and the merge is the deploy."""
    reply, merged = _approve_with([{"name": "test", "conclusion": "skipped"}])
    assert "merge blocked" in reply
    assert not merged


def test_a_single_neutral_check_cannot_merge() -> None:
    reply, merged = _approve_with([{"name": "test", "conclusion": "neutral"}])
    assert "merge blocked" in reply
    assert not merged


def test_a_green_subset_cannot_merge_when_a_required_job_is_missing() -> None:
    """Only the linter reported; the tests never ran."""
    reply, merged = _approve_with([{"name": "lint", "conclusion": "success"}])
    assert "merge blocked" in reply and "required checks never reported" in reply
    assert "test" in reply
    assert not merged


def test_every_required_job_green_can_merge() -> None:
    reply, merged = _approve_with(
        [
            {"name": "lint", "conclusion": "success"},
            {"name": "test", "conclusion": "success"},
        ]
    )
    assert "Approved & merged" in reply
    assert merged


def test_required_checks_stay_enforced_when_the_shared_model_is_missing() -> None:
    """The gate must not soften just because the shared model cannot be imported.

    On a branch without ``ci_health`` the import fails; a literal fallback keeps
    the rule instead of silently skipping it.
    """
    import builtins

    from genesis_protocol.updates import github_prs

    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "genesis_protocol.evolution.ci_health":
            raise ImportError("simulated: model not on this branch")
        return real_import(name, *args, **kwargs)

    builtins.__import__ = fake_import
    try:
        required = github_prs._required_checks()
    finally:
        builtins.__import__ = real_import

    assert required == frozenset({"lint", "test"})


# ------------------------------------------------------------------
# Signature gate: an unsigned or unverified head must never merge
# ------------------------------------------------------------------
def _verification_http(verdicts, commits=None):
    """Fake http with per-SHA verification verdicts (checks always green)."""
    calls = []

    def http(method, url, payload):
        calls.append((method, url, payload))
        if method == "GET":
            if re.search(r"/pulls/\d+/commits", url):
                return commits if commits is not None else [{"sha": s} for s in verdicts]
            if "/commits/" in url and not url.endswith("/check-runs"):
                sha = url.rsplit("/", 1)[-1]
                return {
                    "sha": sha,
                    "commit": {
                        "verification": verdicts.get(
                            sha, {"verified": False, "reason": "unknown"}
                        )
                    },
                }
            if "/check-runs" in url:
                return _green_checks(method, url, payload)
            return [_pr(7, "agent work")]
        return {"merged": True, "sha": "merged-sha"}

    http.calls = calls
    return http


def test_transport_refuses_unsigned_commit() -> None:
    http = _verification_http({"abc1234def": {"verified": False, "reason": "unsigned"}})
    reply = GitHubPRTransport("o/r", "tok", http=http).approve("7")
    assert "not signed" in reply
    assert [c for c in http.calls if c[0] == "PUT"] == []


def test_transport_refuses_unverified_email_signature() -> None:
    http = _verification_http(
        {"abc1234def": {"verified": False, "reason": "unverified_email"}}
    )
    reply = GitHubPRTransport("o/r", "tok", http=http).approve("7")
    assert "not signed" in reply and "unverified_email" in reply
    assert [c for c in http.calls if c[0] == "PUT"] == []


def test_transport_checks_every_commit_not_just_the_head() -> None:
    """An unsigned commit buried mid-branch still lands on a squash merge."""
    http = _verification_http(
        {
            "abc1234def": {"verified": True, "reason": "valid"},
            "badc0ffee1": {"verified": False, "reason": "unsigned"},
        },
        commits=[{"sha": "abc1234def"}, {"sha": "badc0ffee1"}],
    )
    reply = GitHubPRTransport("o/r", "tok", http=http).approve("7")
    assert "badc0ffee1" in reply
    assert [c for c in http.calls if c[0] == "PUT"] == []


def test_transport_refuses_when_commits_cannot_be_read() -> None:
    http = _verification_http({}, commits={"message": "Resource not accessible"})
    reply = GitHubPRTransport("o/r", "tok", http=http).approve("7")
    assert "commits could not be read" in reply
    assert [c for c in http.calls if c[0] == "PUT"] == []


def test_transport_refuses_when_pr_reports_no_commits() -> None:
    http = _verification_http({}, commits=[])
    reply = GitHubPRTransport("o/r", "tok", http=http).approve("7")
    assert "no commits" in reply
    assert [c for c in http.calls if c[0] == "PUT"] == []


def test_signature_check_is_explicitly_optional() -> None:
    """The opt-out exists for tests/legacy callers and is never the default."""
    http = _verification_http({"abc1234def": {"verified": False, "reason": "unsigned"}})
    transport = GitHubPRTransport("o/r", "tok", http=http, require_signatures=False)
    assert "Approved & merged" in transport.approve("7")

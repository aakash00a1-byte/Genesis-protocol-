"""Tests for the self-improvement launcher (scripts/self_improve.py).

The launcher only *starts* an OpenHands conversation and never merges, so the
tests cover the pure pieces: the task prompt is self-contained, and a dry run
prints the prompt without touching the network.
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "self_improve.py"


def _load():
    spec = importlib.util.spec_from_file_location("self_improve", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_approval_package_imports_from_another_cwd(tmp_path) -> None:
    """Regression: `python3 scripts/self_improve.py` from any cwd.

    Python puts scripts/ on sys.path, not the repo root, so the approval
    package failed to import and every /approve was silently ignored.
    """
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--check-approvals"],
        capture_output=True,
        text=True,
        cwd=str(tmp_path),
        timeout=30,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "OK" in proc.stdout


def test_task_prompt_is_self_contained() -> None:
    module = _load()
    text = module.TASK.format(repo="owner/repo", branch="main", topic="harden the relay")
    # Must name the repo/branch, forbid merging, and point at the real tests.
    assert "owner/repo" in text and "main" in text
    assert "harden the relay" in text
    assert "Do NOT merge" in text
    assert "tests/" in text


def test_dry_run_prints_prompt_without_network() -> None:
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--dry-run"],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0
    assert "PULL REQUEST" in proc.stdout or "improvement" in proc.stdout


def test_start_conversation_shape(monkeypatch) -> None:
    module = _load()
    captured: dict = {}

    def _fake_api(method, path, payload=None):
        captured["method"] = method
        captured["path"] = path
        captured["payload"] = payload
        return {"id": "task-1", "app_conversation_id": "conv-1"}

    monkeypatch.setattr(module, "_api", _fake_api)
    monkeypatch.setattr(module, "REPO", "owner/repo")
    monkeypatch.setattr(module, "BRANCH", "main")
    start = module.start_conversation("harden the relay")
    assert captured["method"] == "POST"
    assert captured["path"] == "/api/v1/app-conversations"
    assert captured["payload"]["selected_repository"] == "owner/repo"
    assert captured["payload"]["selected_branch"] == "main"
    assert "harden the relay" in captured["payload"]["initial_message"]["content"][0]["text"]
    assert start["app_conversation_id"] == "conv-1"


def test_slug_is_branch_safe() -> None:
    module = _load()
    slug = module._slug("Harden the relay: retries, edge-cases!")
    assert slug == "harden-the-relay-retries-edge-cases"
    assert " " not in slug and ":" not in slug


def test_open_agent_prs_filters_to_agent_branches(monkeypatch) -> None:
    module = _load()
    monkeypatch.setattr(
        module,
        "_github",
        lambda *a, **k: [
            {"head": {"ref": "agent/self-improve-x"}},
            {"head": {"ref": "feature/human-work"}},
            {"head": {"ref": "agent/self-improve-y"}},
        ],
    )
    assert len(module.open_agent_prs()) == 2


def test_run_cycle_pauses_when_too_many_agent_prs(monkeypatch) -> None:
    module = _load()
    monkeypatch.setattr(module, "MAX_OPEN_PRS", 1)
    monkeypatch.setattr(module, "open_agent_prs", lambda: [{"number": 1}])
    started: list = []
    monkeypatch.setattr(module, "start_conversation", lambda topic: started.append(topic) or {})
    monkeypatch.setattr(module, "_notify", lambda text: None)
    module.run_cycle(0)
    assert started == []


def _github_with_mergeability(prs: list[dict], detail: dict[int, dict]):
    def _fake(method, path, payload=None):
        if "?" in path:
            return prs
        return detail[int(path.rsplit("/", 1)[-1])]

    return _fake


def test_open_agent_prs_excludes_prs_that_cannot_merge(monkeypatch) -> None:
    """Regression: a conflicted PR must not hold a review slot forever.

    PR #15 sat at mergeable=false / mergeable_state=dirty and the loop logged
    "5 agent PRs already await review; skipping this cycle" for two days.
    """
    module = _load()
    prs = [
        {"number": 15, "head": {"ref": "agent/self-improve-conflicted"}},
        {"number": 16, "head": {"ref": "agent/self-improve-clean"}},
        {"number": 17, "head": {"ref": "agent/self-improve-stale"}},
        {"number": 18, "head": {"ref": "feature/human-work"}},
    ]
    detail = {
        15: {"mergeable": False, "mergeable_state": "dirty"},
        16: {"mergeable": True, "mergeable_state": "unstable"},
        17: {"mergeable": True, "mergeable_state": "dirty"},
    }
    monkeypatch.setattr(module, "_github", _github_with_mergeability(prs, detail))
    assert [p["number"] for p in module.open_agent_prs()] == [16]


def test_open_agent_prs_keeps_prs_with_unknown_mergeability(monkeypatch) -> None:
    module = _load()
    prs = [{"number": 5, "head": {"ref": "agent/self-improve-x"}}]
    monkeypatch.setattr(module, "_github", _github_with_mergeability(prs, {5: {}}))
    assert len(module.open_agent_prs()) == 1


def test_run_cycle_not_blocked_by_unmergeable_agent_pr(monkeypatch) -> None:
    module = _load()
    monkeypatch.setattr(module, "MAX_OPEN_PRS", 1)
    prs = [{"number": 15, "head": {"ref": "agent/self-improve-conflicted"}}]
    detail = {15: {"mergeable": False, "mergeable_state": "dirty"}}
    monkeypatch.setattr(module, "_github", _github_with_mergeability(prs, detail))
    started: list = []

    def _start(topic: str) -> dict:
        started.append(topic)
        raise RuntimeError("stop after the slot check")

    monkeypatch.setattr(module, "start_conversation", _start)
    monkeypatch.setattr(module, "_notify", lambda text: None)
    module.run_cycle(0)
    assert started, "a conflicted PR must not pause the loop"


def test_choose_topic_falls_back_to_rotation_without_backlog(monkeypatch) -> None:
    module = _load()
    monkeypatch.setattr(module, "EVOLUTION_BACKLOG", "/nonexistent/backlog.jsonl")
    assert module.choose_topic(0) == module.TOPICS[0]


def test_choose_topic_prefers_highest_priority_evolution_proposal(monkeypatch, tmp_path) -> None:
    import json

    module = _load()
    backlog = tmp_path / "backlog.jsonl"
    backlog.write_text(
        json.dumps(
            {
                "proposals": [
                    {"title": "low", "priority": 0.2},
                    {"title": "Fix gateway: credential leak", "priority": 0.9},
                ]
            }
        )
        + "\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(module, "EVOLUTION_BACKLOG", str(backlog))
    assert module.choose_topic(0) == "Fix gateway: credential leak"


def test_choose_topic_ignores_corrupt_backlog(monkeypatch, tmp_path) -> None:
    module = _load()
    backlog = tmp_path / "backlog.jsonl"
    backlog.write_text("not json\n", encoding="utf-8")
    monkeypatch.setattr(module, "EVOLUTION_BACKLOG", str(backlog))
    assert module.choose_topic(1) == module.TOPICS[1]


def test_choose_topic_skips_focuses_with_an_open_pr(monkeypatch, tmp_path) -> None:
    import json

    module = _load()
    backlog = tmp_path / "backlog.jsonl"
    backlog.write_text(
        json.dumps(
            {
                "proposals": [
                    {"title": "top idea", "priority": 0.9},
                    {"title": "second idea", "priority": 0.5},
                ]
            }
        )
        + "\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(module, "EVOLUTION_BACKLOG", str(backlog))
    taken = {module._slug("top idea")}
    assert module.choose_topic(0, taken) == "second idea"


def test_choose_topic_rotates_when_every_focus_is_taken(monkeypatch) -> None:
    module = _load()
    monkeypatch.setattr(module, "EVOLUTION_BACKLOG", "/nonexistent/backlog.jsonl")
    taken = {module._slug(t) for t in module.TOPICS}
    # Nothing left to pick, so it must still return a usable topic.
    assert module.choose_topic(3, taken) in module.TOPICS


def test_a_merged_topic_is_reported_as_taken(monkeypatch) -> None:
    """A merged focus is done. Without this the next cycle redoes it."""
    module = _load()

    def fake_github(method, path, payload=None):
        assert "state=closed" in path
        return [
            {"title": "chore(agent): tighten input validation", "merged_at": "2026-12-31T00:10:00Z"},
            # Closed without merging: the work is not on main, so it stays free.
            {"title": "chore(agent): never landed", "merged_at": None},
            # Merged, but long past the lookback window.
            {"title": "chore(agent): ancient work", "merged_at": "2020-01-01T00:00:00Z"},
        ]

    monkeypatch.setattr(module, "_github", fake_github)
    slugs = module.merged_topic_slugs(days=14)
    assert slugs == {module._slug("tighten input validation")}


def test_a_merged_topic_is_skipped_by_choose_topic(monkeypatch, tmp_path) -> None:
    module = _load()
    backlog = tmp_path / "backlog.jsonl"
    backlog.write_text(
        json.dumps({"proposals": [{"title": "already done", "priority": 0.9}]}) + "\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(module, "EVOLUTION_BACKLOG", str(backlog))
    monkeypatch.setattr(
        module, "_github", lambda *a, **k: [
            {"title": "chore(agent): already done", "merged_at": "2026-12-31T00:10:00Z"}
        ]
    )
    taken = module.merged_topic_slugs()
    assert module.choose_topic(0, taken) != "already done"


def test_an_unreadable_pr_list_does_not_block_the_cycle(monkeypatch) -> None:
    module = _load()

    def boom(*args, **kwargs):
        raise RuntimeError("HTTP 500")

    monkeypatch.setattr(module, "_github", boom)
    assert module.merged_topic_slugs() == set()


def test_the_patch_is_formatted_against_the_remote_base(monkeypatch) -> None:
    """A stale sandbox `main` must not put merged commits back in the patch."""
    module = _load()
    commands: list[str] = []
    monkeypatch.setattr(module, "_agent_server", lambda app_id: ("http://sandbox", "key"))

    def fake_bash(base, key, command):
        commands.append(command)
        if "format-patch" in command:
            return "From abc Mon Sep 17 00:00:00 2001\nSubject: [PATCH] one\n"
        return ""

    monkeypatch.setattr(module, "_sandbox_bash", fake_bash)
    patch = module.get_patch("app-1")

    assert patch and "Subject: [PATCH] one" in patch
    assert any("git fetch --quiet origin main" in c for c in commands), commands
    assert any("format-patch origin/main..HEAD" in c for c in commands), commands
    assert not any(
        "format-patch main..HEAD" in c for c in commands
    ), "the stale local ref must not be used when the fetch worked"


def test_a_failed_fetch_falls_back_to_the_local_ref(monkeypatch) -> None:
    """No network in the sandbox is not a reason to lose the agent's work."""
    module = _load()
    commands: list[str] = []
    monkeypatch.setattr(module, "_agent_server", lambda app_id: ("http://sandbox", "key"))

    def fake_bash(base, key, command):
        commands.append(command)
        if "git fetch" in command:
            raise RuntimeError("could not resolve host")
        if "format-patch" in command:
            return "From abc Mon Sep 17 00:00:00 2001\nSubject: [PATCH] one\n"
        return ""

    monkeypatch.setattr(module, "_sandbox_bash", fake_bash)
    patch = module.get_patch("app-1")

    assert patch is not None
    assert any("format-patch main..HEAD" in c for c in commands), commands


def test_the_patch_drops_commits_an_open_pr_already_carries(monkeypatch) -> None:
    """A cycle inherits the last cycle's commits; only its own may be landed.

    #357-#362 each re-landed everything before it because the workspace keeps
    the unmerged commits and they are all inside origin/main..HEAD.
    """
    module = _load()
    commands: list[str] = []
    monkeypatch.setattr(module, "_agent_server", lambda app_id: ("http://sandbox", "key"))

    def fake_bash(base, key, command):
        commands.append(command)
        if "rev-list --reverse" in command:
            return "aaaa1111\nbbbb2222\n"
        if "rev-list origin/agent/self-improve-old" in command:
            return "aaaa1111\n"
        if "rev-parse bbbb2222^" in command:
            return "aaaa1111\n"
        if "format-patch" in command:
            return "From abc Mon Sep 17 00:00:00 2001\nSubject: [PATCH] new\n"
        return ""

    def fake_github(method, path, payload=None):
        return [{"head": {"ref": "agent/self-improve-old"}}]

    monkeypatch.setattr(module, "_sandbox_bash", fake_bash)
    monkeypatch.setattr(module, "_github", fake_github)
    patch = module.get_patch("app-1")

    assert patch and "Subject: [PATCH] new" in patch
    assert any("format-patch aaaa1111..HEAD" in c for c in commands), commands
    assert not any("format-patch origin/main..HEAD" in c for c in commands), commands


def test_a_commit_already_pushed_is_dropped_even_when_no_pr_lists_it(monkeypatch) -> None:
    """A squash merge rewrites the SHA, so the branch is the only trace left.

    Without this the workspace keeps replaying commits whose content is already
    on main, and the patch cannot apply at all.
    """
    module = _load()
    commands: list[str] = []
    monkeypatch.setattr(module, "_agent_server", lambda app_id: ("http://sandbox", "key"))

    def fake_bash(base, key, command):
        commands.append(command)
        if "rev-list --reverse" in command:
            return "old11111\nnew22222\n"
        if "rev-list --remotes" in command:
            return "old11111\n"
        if "rev-parse new22222^" in command:
            return "old11111\n"
        if "format-patch" in command:
            return "From abc Mon Sep 17 00:00:00 2001\nSubject: [PATCH] new\n"
        return ""

    monkeypatch.setattr(module, "_sandbox_bash", fake_bash)
    monkeypatch.setattr(module, "_github", lambda *a, **k: [])
    patch = module.get_patch("app-1")

    assert patch and "Subject: [PATCH] new" in patch
    assert any("format-patch old11111..HEAD" in c for c in commands), commands


def test_a_cycle_with_nothing_new_opens_no_pr(monkeypatch) -> None:
    """Every commit is already on an open PR: landing it again is the duplicate."""
    module = _load()
    monkeypatch.setattr(module, "_agent_server", lambda app_id: ("http://sandbox", "key"))

    def fake_bash(base, key, command):
        if "rev-list --reverse" in command:
            return "aaaa1111\n"
        if "rev-list origin/agent/self-improve-old" in command:
            return "aaaa1111\n"
        return ""

    monkeypatch.setattr(module, "_sandbox_bash", fake_bash)
    monkeypatch.setattr(module, "_github", lambda *a, **k: [{"head": {"ref": "agent/self-improve-old"}}])

    assert module.get_patch("app-1") is None


def test_a_branch_that_is_not_an_agent_pr_is_ignored(monkeypatch) -> None:
    """Only agent branches can hold this workspace's commits."""
    module = _load()
    commands: list[str] = []
    monkeypatch.setattr(module, "_agent_server", lambda app_id: ("http://sandbox", "key"))

    def fake_bash(base, key, command):
        commands.append(command)
        if "rev-list --reverse" in command:
            return "aaaa1111\n"
        if "format-patch" in command:
            return "From abc Mon Sep 17 00:00:00 2001\nSubject: [PATCH] one\n"
        return ""

    monkeypatch.setattr(module, "_sandbox_bash", fake_bash)
    monkeypatch.setattr(module, "_github", lambda *a, **k: [{"head": {"ref": "feature/human"}}])

    assert module.get_patch("app-1") is not None
    assert not any("git fetch --quiet origin feature/human" in c for c in commands), commands


def test_land_pr_reuses_existing_pr_on_422(monkeypatch, tmp_path) -> None:
    module = _load()
    calls = []

    def fake_git(*args, **kwargs):
        class R:
            returncode = 0
            stderr = ""

        return R()

    def fake_github(method, path, payload=None):
        calls.append((method, path))
        if method == "POST":
            raise RuntimeError('POST /pulls -> HTTP 422: {"message":"Validation Failed"}')
        return [{"html_url": "https://github.com/o/r/pull/7", "number": 7}]

    monkeypatch.setattr(module, "_git", fake_git)
    monkeypatch.setattr(module, "_github", fake_github)
    monkeypatch.setattr(module, "_land_signed", lambda *a, **k: "cafebabe1234")
    url = module.land_pr("diff --git a/x b/x\n", "some focus", "app123")
    assert url == "https://github.com/o/r/pull/7"
    assert any(m == "GET" and "pulls?head=" in p for m, p in calls)


def test_relanding_refreshes_the_evidence_in_the_existing_pr_body(monkeypatch) -> None:
    """A re-land moves the head, so the body must be rewritten for the new sha."""
    module = _load()
    patched = []

    def fake_github(method, path, payload=None):
        if method == "POST":
            raise RuntimeError("POST /pulls -> HTTP 422: already exists")
        if method == "PATCH":
            patched.append((path, payload))
            return {"html_url": "https://github.com/o/r/pull/7", "number": 7}
        return [{"html_url": "https://github.com/o/r/pull/7", "number": 7, "head": {"ref": "agent/x"}}]

    monkeypatch.setattr(module, "_git", lambda *a, **k: subprocess.CompletedProcess(a, 0, "", ""))
    monkeypatch.setattr(module, "_github", fake_github)
    monkeypatch.setattr(module, "_land_signed", lambda *a, **k: "newhead0sha")
    monkeypatch.setattr(module, "_dispatch_ci", lambda ref: None)

    verdict = _Verdict(True)
    module.land_pr("diff --git a/x b/x\n", "some focus", "app123", verification=verdict)

    assert patched, "the reused PR body was not refreshed"
    path, payload = patched[0]
    assert path == "/repos/" + module.REPO + "/pulls/7"
    assert "landed commit: `newhead0sha`" in payload["body"]


def test_land_pr_reraises_unexpected_http_error(monkeypatch) -> None:
    module = _load()

    def fake_git(*args, **kwargs):
        class R:
            returncode = 0
            stderr = ""

        return R()

    def fake_github(method, path, payload=None):
        raise RuntimeError("POST /pulls -> HTTP 500: boom")

    monkeypatch.setattr(module, "_git", fake_git)
    monkeypatch.setattr(module, "_github", fake_github)
    monkeypatch.setattr(module, "_land_signed", lambda *a, **k: "cafebabe1234")
    import pytest

    with pytest.raises(RuntimeError):
        module.land_pr("diff --git a/x b/x\n", "some focus", "app123")


def test_pr_number_extracts_trailing_id() -> None:
    module = _load()
    assert module._pr_number("https://github.com/o/r/pull/42") == "42"
    assert module._pr_number("https://github.com/o/r/pull/42/") == "42"
    assert module._pr_number("") == "?"


def test_process_approvals_merges_via_transport(monkeypatch) -> None:
    module = _load()
    module.GH_MERGE_TOKEN = "tok"
    replies: list[str] = []
    monkeypatch.setattr(module, "_notify", lambda text: replies.append(text))
    monkeypatch.setattr(module, "_incoming_commands", lambda: ["/approve 7"])
    monkeypatch.setattr(module, "_clear_commands", lambda: None)

    class Transport:
        def approve(self, token, reason=""):
            return f"✅ Approved & merged: fix relay ({token})"

        def reject(self, token, reason=""):
            return "rejected"

        def status(self, token):
            return "status"

        def list_open(self):
            return []

    monkeypatch.setattr(module, "_transport", lambda: Transport())
    module.process_approvals()
    assert any("Approved & merged" in r for r in replies)


def test_process_approvals_without_token_warns(monkeypatch) -> None:
    module = _load()
    replies: list[str] = []
    monkeypatch.setattr(module, "_notify", lambda text: replies.append(text))
    monkeypatch.setattr(module, "_incoming_commands", lambda: ["/approve 1"])
    monkeypatch.setattr(module, "_transport", lambda: None)
    monkeypatch.setattr(module, "_clear_commands", lambda: None)
    module.process_approvals()
    assert any("merge token" in r for r in replies)


def test_process_approvals_no_commands_is_noop(monkeypatch) -> None:
    module = _load()
    called = {"clear": False}
    monkeypatch.setattr(module, "_incoming_commands", lambda: [])
    monkeypatch.setattr(module, "_clear_commands", lambda: called.update(clear=True))
    module.process_approvals()
    assert called["clear"] is False


def test_a_usage_limit_requeues_the_order_instead_of_burning_it(monkeypatch) -> None:
    """The owner's /do must survive an account limit; that is not their fault."""
    module = _load()
    monkeypatch.setattr(module, "API_KEY", "key")
    monkeypatch.setattr(module, "_space_tasks", lambda: [{"id": "9", "state": "queued", "instruction": "fix it"}])
    patched: list[dict] = []
    monkeypatch.setattr(module, "_space_patch_task", lambda order_id, **kw: patched.append({"id": order_id, **kw}))
    monkeypatch.setattr(module, "_notify", lambda *a, **k: None)
    monkeypatch.setattr(module, "start_conversation_for_work", lambda instruction: {"id": "task-1"})

    def no_start(start):
        module.START_DETAIL = "Usage limit reached. Request a quota increase at /settings/quota"
        return None

    monkeypatch.setattr(module, "poll_until_ready", no_start)

    assert module.process_work_orders() == 1
    assert {"id": "9", "state": "queued", "note": "waiting for capacity"} in patched, patched
    assert not any(p.get("state") == "failed" for p in patched), patched


def test_a_real_start_failure_still_fails_the_order(monkeypatch) -> None:
    """No detail and no limit marker means the order really cannot run."""
    module = _load()
    monkeypatch.setattr(module, "API_KEY", "key")
    monkeypatch.setattr(module, "_space_tasks", lambda: [{"id": "9", "state": "queued", "instruction": "fix it"}])
    patched: list[dict] = []
    monkeypatch.setattr(module, "_space_patch_task", lambda order_id, **kw: patched.append({"id": order_id, **kw}))
    monkeypatch.setattr(module, "_notify", lambda *a, **k: None)
    monkeypatch.setattr(module, "start_conversation_for_work", lambda instruction: None)
    monkeypatch.setattr(module, "START_DETAIL", "HTTP 401: invalid key", raising=False)

    assert module.process_work_orders() == 1
    assert {"id": "9", "state": "failed", "note": "could not start agent"} in patched, patched


def test_start_failure_is_transient_only_for_capacity_limits() -> None:
    module = _load()
    assert module.start_failure_is_transient("Usage limit reached")
    assert module.start_failure_is_transient("429 Too Many Requests")
    assert not module.start_failure_is_transient("HTTP 401: invalid key")
    assert not module.start_failure_is_transient("")


def test_approve_with_no_pr_reports_the_work_order_queue(monkeypatch) -> None:
    """The owner sent /do then /approve: "nothing pending" hid their own order."""
    module = _load()

    class _Transport:
        def list_open(self):
            return []

        def approve(self, *a, **k):
            return "should not be called"

        reject = approve
        status = approve

    monkeypatch.setattr(module, "_incoming_commands", lambda: ["/approve"])
    monkeypatch.setattr(module, "_transport", lambda: _Transport())
    monkeypatch.setattr(module, "_clear_commands", lambda: None)
    monkeypatch.setattr(
        module,
        "_space_tasks",
        lambda: [{"id": "7", "instruction": "fix the loop", "state": "failed", "note": "Usage limit reached"}],
    )
    notices: list[str] = []
    monkeypatch.setattr(module, "_notify", notices.append)

    module.process_approvals()

    assert notices, "the owner must get a reply"
    reply = notices[0]
    assert "Koi pending update nahi hai." in reply
    assert "#7" in reply and "failed" in reply and "Usage limit reached" in reply, reply


def test_approve_reply_is_untouched_when_a_pr_is_pending(monkeypatch) -> None:
    """A real approval must not be padded with queue noise."""
    module = _load()

    class _Transport:
        def list_open(self):
            return [type("U", (), {"id": "5", "priority": 1.0, "title": "t"})()]

        def approve(self, token, reason=""):
            return "✅ merged #5"

        reject = approve
        status = approve

    monkeypatch.setattr(module, "_incoming_commands", lambda: ["/approve 5"])
    monkeypatch.setattr(module, "_transport", lambda: _Transport())
    monkeypatch.setattr(module, "_clear_commands", lambda: None)
    monkeypatch.setattr(module, "_space_tasks", lambda: [{"id": "7", "state": "failed"}])
    notices: list[str] = []
    monkeypatch.setattr(module, "_notify", notices.append)

    module.process_approvals()

    assert notices == ["✅ merged #5"], notices


def test_work_orders_from_payload_normalises_the_queue(monkeypatch) -> None:
    from genesis_protocol.updates import work_orders_from_payload

    orders = work_orders_from_payload(
        [
            {"id": 12, "instruction": "do it", "state": ""},
            {"id": "13", "instruction": "other"},
            "junk",
        ]
    )
    assert [o.id for o in orders] == ["12", "13"]
    assert orders[0].state == "queued", "an empty state must not render as blank"
    assert orders[1].state == "queued"


def test_requeue_stuck_orders_requeues_only_running(monkeypatch) -> None:
    """Regression: an order left ``running`` by a dead run must be requeued.

    Otherwise the order is stranded forever: the loop only ever starts orders
    in state ``queued``.
    """
    module = _load()
    monkeypatch.setattr(
        module,
        "_space_tasks",
        lambda: [
            {"id": "1", "state": "running"},
            {"id": "2", "state": "queued"},
            {"id": "3", "state": "done"},
        ],
    )
    patched: list[dict] = []
    monkeypatch.setattr(module, "_space_patch_task", lambda order_id, **kw: patched.append({"id": order_id, **kw}))

    module._requeue_stuck_orders()

    assert patched == [{"id": "1", "state": "queued", "note": "requeued after restart"}]


# ------------------------------------------------------------------
# Independent verification wiring (audit §15 / §16)
# ------------------------------------------------------------------
class _Verdict:
    def __init__(self, accepted, reasons=None):
        self.accepted = accepted
        self.reasons = reasons or []
        self.landed_sha = ""
        self.patch_sha = "deadbeef"
        self.changed_paths = []
        self.path_violations = []
        self.secret_findings = []
        self.tests_run = True
        self.tests_passed = accepted
        self.verifier_passed = accepted
        self.verifier_score = 0.9 if accepted else 0.1

    def evidence_block(self):
        return (
            "### Independent verification (Genesis gate)\n\n"
            f"- landed commit: `{self.landed_sha or 'pending'}`\n"
        )


def test_verify_patch_returns_none_when_disabled(monkeypatch) -> None:
    module = _load()
    monkeypatch.setattr(module, "VERIFY_ENABLED", False)
    assert module._verify_patch("diff --git a/x b/x\n") is None


def test_verify_patch_fails_closed_when_gate_unavailable(monkeypatch) -> None:
    """A gate that will not import must block, not silently allow."""
    module = _load()
    monkeypatch.setattr(module, "VERIFY_ENABLED", True)
    import builtins

    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "patch_verification":
            raise ImportError("no gate")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    verdict = module._verify_patch("diff --git a/x b/x\n")
    assert verdict is not None and verdict.accepted is False


def test_run_cycle_does_not_land_when_verification_rejects(monkeypatch) -> None:
    """The central invariant: a rejected patch opens no PR."""
    module = _load()
    landed = []
    monkeypatch.setattr(module, "MAX_OPEN_PRS", 99)
    monkeypatch.setattr(module, "open_agent_prs", lambda: [])
    monkeypatch.setattr(module, "choose_topic", lambda i, taken: "a topic")
    monkeypatch.setattr(module, "start_conversation", lambda topic: {"id": "app1"})
    monkeypatch.setattr(module, "poll_until_ready", lambda start: "app1")
    monkeypatch.setattr(module, "wait_until_finished", lambda app_id: True)
    monkeypatch.setattr(module, "get_patch", lambda app_id: "diff --git a/x b/x\n")
    monkeypatch.setattr(module, "_verify_patch", lambda patch: _Verdict(False, ["tests failed"]))
    monkeypatch.setattr(module, "land_pr", lambda *a, **k: landed.append(a) or "url")
    notes: list[str] = []
    monkeypatch.setattr(module, "_notify", lambda text, **kw: notes.append(text))

    module.run_cycle(0)

    assert landed == []  # no PR was opened
    assert any("verification FAILED" in n for n in notes)


def test_run_cycle_lands_when_verification_accepts(monkeypatch) -> None:
    module = _load()
    landed = []
    monkeypatch.setattr(module, "MAX_OPEN_PRS", 99)
    monkeypatch.setattr(module, "open_agent_prs", lambda: [])
    monkeypatch.setattr(module, "choose_topic", lambda i, taken: "a topic")
    monkeypatch.setattr(module, "start_conversation", lambda topic: {"id": "app1"})
    monkeypatch.setattr(module, "poll_until_ready", lambda start: "app1")
    monkeypatch.setattr(module, "wait_until_finished", lambda app_id: True)
    monkeypatch.setattr(module, "get_patch", lambda app_id: "diff --git a/x b/x\n")
    monkeypatch.setattr(module, "_verify_patch", lambda patch: _Verdict(True))
    monkeypatch.setattr(
        module, "land_pr", lambda *a, **k: landed.append(k.get("verification")) or "http://pr/1"
    )
    monkeypatch.setattr(module, "_notify", lambda text, **kw: None)

    module.run_cycle(0)

    assert len(landed) == 1
    assert landed[0] is not None and landed[0].accepted is True


def test_land_pr_puts_evidence_in_the_pr_body(monkeypatch) -> None:
    module = _load()
    posted = {}

    def fake_git(*args, **kwargs):
        class R:
            returncode = 0
            stderr = ""
            stdout = "cafebabe1234"

        return R()

    def fake_github(method, path, payload=None):
        if method == "POST":
            posted.update(payload)
            return {"html_url": "https://github.com/o/r/pull/9"}
        return []

    monkeypatch.setattr(module, "_git", fake_git)
    monkeypatch.setattr(module, "_github", fake_github)
    monkeypatch.setattr(module, "_land_signed", lambda *a, **k: "cafebabe1234")
    verdict = _Verdict(True)
    module.land_pr("diff --git a/x b/x\n", "focus", "app1", verification=verdict)
    assert "Independent verification" in posted["body"]
    assert verdict.landed_sha == "cafebabe1234"


# ----------------------------------------------------------------------
# The shipped evolution backlog (genesis_v5/data/evolution/backlog.jsonl)
#
# The backlog is what lets the loop pick its own highest-priority work
# instead of rotating a fixed list. These tests assert the shipped file is a
# real EvolutionReport the agent could have written, and that it actually
# steers the loop. The schema is taken from the dataclasses themselves, so a
# field rename fails here instead of silently shipping a stale file.
# ----------------------------------------------------------------------
def _backlog_records():
    import json

    path = ROOT / "genesis_v5" / "data" / "evolution" / "backlog.jsonl"
    assert path.exists(), f"the evolution backlog is missing: {path}"
    lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert lines, "the backlog must carry at least one cycle"
    return [json.loads(ln) for ln in lines]


def _evolution_schema():
    """The exact keys EvolutionReport/Proposal.to_dict() emit."""
    sys.path.insert(0, str(ROOT / "genesis_v5"))
    from genesis.agents.base import AgentTask
    from genesis.evolution.evolution import EvolutionAgent, EvolutionConfig

    agent = EvolutionAgent(config=EvolutionConfig(enabled=True, persist=False))
    task = AgentTask(
        agent="evolution",
        instruction="observe",
        metadata={"signals": [{"kind": "weakness", "component": "c", "what": "w"}]},
    )
    report = agent.run(task).output
    return set(report), set(report["proposals"][0])


def test_shipped_backlog_matches_the_real_evolution_report_schema() -> None:
    report_keys, proposal_keys = _evolution_schema()
    for record in _backlog_records():
        assert set(record) == report_keys, set(record) ^ report_keys
        for proposal in record["proposals"]:
            assert set(proposal) == proposal_keys, set(proposal) ^ proposal_keys


def test_shipped_backlog_is_review_gated_and_never_bypassable() -> None:
    """A proposal is text; it may never opt out of review or the authority layer."""
    for record in _backlog_records():
        assert record["requires_review"] is True
        assert record["bypass_available"] is False
        for proposal in record["proposals"]:
            assert proposal["requires_review"] is True
            assert proposal["requires_authority"] is True
            assert proposal["status"] == "proposed"


def test_shipped_backlog_proposals_are_well_formed() -> None:
    for record in _backlog_records():
        for proposal in record["proposals"]:
            assert proposal["title"].strip()
            assert proposal["area"].strip()
            assert proposal["kind"] in {"fix", "investigate", "improve"}
            assert 0.0 <= proposal["priority"] <= 1.0
            assert proposal["severity"] in {"low", "medium", "high", "critical"}
            assert isinstance(proposal["evidence"], list) and proposal["evidence"]


def test_shipped_backlog_steers_the_loop(monkeypatch) -> None:
    """The loop's default path must resolve to the shipped proposals."""
    module = _load()
    monkeypatch.setattr(
        module, "EVOLUTION_BACKLOG",
        str(ROOT / "genesis_v5" / "data" / "evolution" / "backlog.jsonl"),
    )
    titles = module.evolution_topics()
    assert titles, "evolution_topics() must read the shipped backlog"
    # Highest priority first, and the top focus is what the loop would take.
    assert module.choose_topic(0) == titles[0]
    records = _backlog_records()
    top = max(
        (p for r in records for p in r["proposals"]),
        key=lambda p: p["priority"],
    )
    assert titles[0] == top["title"]


def test_shipped_backlog_proposals_are_unique() -> None:
    """Duplicate focuses would make the loop pick the same work twice."""
    titles = [p["title"] for r in _backlog_records() for p in r["proposals"]]
    assert len(titles) == len(set(titles))
# --------------------------------------------------------------------------
# Credential preflight. Regression: a set-but-rejected OPENHANDS_API_KEY made
# every cycle fail with 401 NoCredentialsError while the scheduler stayed green,
# so the outage was invisible and PR proposals silently stopped.
# --------------------------------------------------------------------------
class _FakeResponse:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return b'{"language":"en"}'


def test_preflight_ok_when_key_is_accepted(monkeypatch) -> None:
    module = _load()
    monkeypatch.setattr(module, "API_KEY", "sk-oh-good")
    monkeypatch.setattr(module.urllib.request, "urlopen", lambda req, timeout=0: _FakeResponse())
    ok, reason = module.check_openhands_credentials()
    assert ok is True and reason == "ok"


def test_preflight_rejects_a_set_but_unauthorized_key(monkeypatch) -> None:
    """The exact production failure: key present, API answers 401."""
    module = _load()
    monkeypatch.setattr(module, "API_KEY", "sk-oh-stale")

    def _raise(req, timeout=0):
        raise module.urllib.error.HTTPError(
            req.full_url, 401, "Unauthorized", {}, None  # type: ignore[arg-type]
        )

    monkeypatch.setattr(module.urllib.request, "urlopen", _raise)
    ok, reason = module.check_openhands_credentials()
    assert ok is False
    assert "rejected" in reason and "OPENHANDS_API_KEY" in reason


def test_preflight_flags_missing_key(monkeypatch) -> None:
    module = _load()
    monkeypatch.setattr(module, "API_KEY", "")
    ok, reason = module.check_openhands_credentials()
    assert ok is False and "not set" in reason


def test_main_stops_and_alerts_when_credentials_are_rejected(monkeypatch, capsys) -> None:
    """A rejected key must stop the run with a non-zero exit and one alert."""
    module = _load()
    monkeypatch.setattr(module, "API_KEY", "sk-oh-stale")
    monkeypatch.setattr(module, "check_openhands_credentials", lambda: (False, "rejected: 401"))
    alerted: list[str] = []
    monkeypatch.setattr(module, "_credential_alert", lambda reason: alerted.append(reason))
    monkeypatch.setattr(module, "run_cycle", lambda index: (_ for _ in ()).throw(AssertionError("must not run")))
    monkeypatch.setattr(module.sys, "argv", ["self_improve.py", "--once"])

    rc = module.main()

    assert rc == 1
    assert alerted == ["rejected: 401"]


def test_credential_alert_fires_once_per_process(monkeypatch) -> None:
    module = _load()
    monkeypatch.setattr(module, "_CREDENTIAL_ALERTED", False)
    sent: list[str] = []
    monkeypatch.setattr(module, "_notify", lambda text, **kw: sent.append(text))
    module._credential_alert("boom")
    module._credential_alert("boom again")
    assert len(sent) == 1


def test_run_cycle_alerts_on_midrun_credential_revocation(monkeypatch) -> None:
    module = _load()
    monkeypatch.setattr(module, "MAX_OPEN_PRS", 99)
    monkeypatch.setattr(module, "open_agent_prs", lambda: [])
    monkeypatch.setattr(module, "choose_topic", lambda i, taken: "topic")

    def _revoked(topic):
        raise RuntimeError('POST /api/v1/app-conversations -> HTTP 401: {"error":"NoCredentialsError"}')

    monkeypatch.setattr(module, "start_conversation", _revoked)
    alerts: list[str] = []
    monkeypatch.setattr(module, "_credential_alert", lambda reason: alerts.append(reason))

    module.run_cycle(0)

    assert len(alerts) == 1 and "NoCredentialsError" in alerts[0]



def test_open_agent_prs_fails_safe_on_unexpected_body(monkeypatch) -> None:
    """A non-list /pulls body must not read as 'no open PRs'.

    Failing open here would let the loop open a PR past the review cap; the
    count must fail closed instead.
    """
    import pytest

    module = _load()
    monkeypatch.setattr(module, "_github", lambda *a, **k: {"message": "Bad credentials"})
    with pytest.raises(RuntimeError):
        module.open_agent_prs()


def test_run_cycle_skips_when_pr_count_is_unavailable(monkeypatch) -> None:
    """An unreadable count skips the cycle instead of starting new work."""
    module = _load()

    def _boom():
        raise RuntimeError("GET /pulls -> HTTP 403")

    monkeypatch.setattr(module, "open_agent_prs", _boom)
    started: list = []
    monkeypatch.setattr(module, "start_conversation", lambda topic: started.append(topic) or {})
    module.run_cycle(0)
    assert started == []


def test_github_transport_error_is_a_runtime_error(monkeypatch) -> None:
    """A DNS/timeout failure must not surface as a bare None."""
    import urllib.error
    import urllib.request

    import pytest

    module = _load()

    def _fail(*a, **k):
        raise urllib.error.URLError("name resolution failed")

    monkeypatch.setattr(urllib.request, "urlopen", _fail)
    with pytest.raises(RuntimeError):
        module._github("GET", "/repos/x/y/pulls")


def test_dispatch_ci_posts_to_the_ci_workflow(monkeypatch) -> None:
    """CI must be dispatched by name for an agent PR.

    An agent PR is opened with the default GITHUB_TOKEN, whose events GitHub
    suppresses, so `on: pull_request` never fires. The harness must ask CI to
    run against the branch instead.
    """
    module = _load()
    seen: dict = {}

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def _urlopen(req, timeout=30):
        seen["url"] = req.full_url
        seen["method"] = req.get_method()
        seen["ref"] = json.loads(req.data.decode())["ref"]
        return _Resp()

    monkeypatch.setattr(urllib.request, "urlopen", _urlopen)
    module._dispatch_ci("agent/self-improve-x")

    assert seen["url"].endswith("/actions/workflows/ci.yml/dispatches")
    assert seen["method"] == "POST"
    assert seen["ref"] == "agent/self-improve-x"


def test_dispatch_ci_never_raises_when_the_call_fails(monkeypatch) -> None:
    """CI dispatch is best effort: a failure must not break the PR landing."""
    import urllib.error
    import urllib.request

    module = _load()

    def _fail(*a, **k):
        raise urllib.error.HTTPError("u", 403, "no", {}, None)

    monkeypatch.setattr(urllib.request, "urlopen", _fail)
    module._dispatch_ci("agent/self-improve-x")  # must not raise


def test_working_tree_changes_reads_files_and_deletions(monkeypatch, tmp_path) -> None:
    module = _load()
    (tmp_path / "a.py").write_bytes(b"x = 1\n")

    class R:
        returncode = 0
        stdout = "M\ta.py\nD\told.py\n"

    monkeypatch.setattr(module, "_ROOT", str(tmp_path))
    monkeypatch.setattr(module, "_git", lambda *a, **k: R())

    additions, deletions = module._working_tree_changes()

    assert additions == {"a.py": b"x = 1\n"}
    assert deletions == ["old.py"]


def test_land_signed_commits_on_the_base_sha(monkeypatch) -> None:
    """The landed sha is the API's signed commit, not a local HEAD."""
    module = _load()
    import genesis_protocol.evolution.signed_landing as signed_landing

    class R:
        returncode = 0
        stdout = "basesha\n"

    captured: dict = {}

    def fake_land_signed(**kwargs):
        captured.update(kwargs)
        return "signed0sha"

    monkeypatch.setattr(module, "_git", lambda *a, **k: R())
    monkeypatch.setattr(module, "_working_tree_changes", lambda: ({"a.py": b"1"}, []))
    monkeypatch.setattr(signed_landing, "land_signed", fake_land_signed)

    assert module._land_signed("agent/x", "a topic", "app1") == "signed0sha"
    assert captured["base_sha"] == "basesha"
    assert captured["repo"] == module.REPO
    assert captured["additions"] == {"a.py": b"1"}


def test_land_pr_dispatches_ci_for_the_new_branch(monkeypatch) -> None:
    """Opening a PR must also ask for its CI."""
    module = _load()
    monkeypatch.setattr(module, "_git", lambda *a: subprocess.CompletedProcess(a, 0, "", ""))
    monkeypatch.setattr(module, "_github", lambda *a, **k: {
        "html_url": "https://github.com/x/y/pull/1",
        "head": {"ref": "agent/self-improve-x"},
    })
    monkeypatch.setattr(module, "_land_signed", lambda *a, **k: "cafebabe1234")
    dispatched: list = []
    monkeypatch.setattr(module, "_dispatch_ci", lambda ref: dispatched.append(ref))

    url = module.land_pr("diff --git a/x b/x\n", "topic", "app-1")
    assert url == "https://github.com/x/y/pull/1"
    assert dispatched == ["agent/self-improve-x"]


# ---------------------------------------------------------------------------
# Evolution backlog: the committed file must be real, and the harness must
# actually consume it (SELF_IMPROVE_EVOLUTION_BACKLOG -> evolution_topics()).
# ---------------------------------------------------------------------------
BACKLOG = ROOT / "genesis_v5" / "data" / "evolution" / "backlog.jsonl"


def test_committed_evolution_backlog_exists_and_is_tracked() -> None:
    """The backlog must be in the repo, not ignored.

    `.gitignore` has a broad `data/` rule, which silently excluded
    genesis_v5/data/evolution/backlog.jsonl from the branch entirely.
    """
    assert BACKLOG.is_file(), f"{BACKLOG} must be committed"
    ignore = subprocess.run(
        ["git", "check-ignore", "-v", str(BACKLOG)],
        capture_output=True,
        text=True,
        cwd=str(ROOT),
    )
    # `git check-ignore` exits 1 (and prints nothing) when the path is tracked.
    assert "backlog.jsonl" not in ignore.stdout or "!" in ignore.stdout, (
        f"backlog is still ignored by {ignore.stdout.strip()}"
    )


def test_committed_evolution_backlog_is_well_formed() -> None:
    """Follow the schema the agent writes: real proposals, not placeholders."""
    records = [json.loads(line) for line in BACKLOG.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert records, "the backlog must not be empty"
    for record in records:
        for key in ("cycle_id", "verdict", "signals", "proposals"):
            assert key in record, f"missing {key}"
        assert record["proposals"], "a record with no proposals is a placeholder"
        for proposal in record["proposals"]:
            for key in (
                "proposal_id",
                "title",
                "area",
                "kind",
                "priority",
                "severity",
                "source_signal_id",
                "requires_review",
                "requires_authority",
            ):
                assert key in proposal, f"proposal missing {key}"
            # Every proposal must be review-gated: the agent changes nothing.
            assert proposal["requires_review"] is True
            assert proposal["requires_authority"] is True
            assert proposal["title"].strip()
            assert 0.0 <= proposal["priority"] <= 1.0


def test_backlog_proposals_reference_a_real_signal() -> None:
    """Evidence-backed: each proposal points at a signal in the same record."""
    for line in BACKLOG.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        record = json.loads(line)
        signal_ids = {s["signal_id"] for s in record["signals"]}
        for proposal in record["proposals"]:
            assert proposal["source_signal_id"] in signal_ids, (
                f"{proposal['proposal_id']} points at a signal that is not in the record"
            )


def test_evolution_topics_loads_the_committed_backlog(monkeypatch) -> None:
    """The real workflow path: the committed file drives the focus rotation."""
    module = _load()
    monkeypatch.setattr(module, "EVOLUTION_BACKLOG", str(BACKLOG))
    topics = module.evolution_topics()
    assert topics, "the harness must read focuses from the committed backlog"

    committed = json.loads(BACKLOG.read_text(encoding="utf-8").splitlines()[0])
    titles = {p["title"] for p in committed["proposals"]}
    assert set(topics) <= titles, "evolution_topics returned a title not in the backlog"


def test_choose_topic_prefers_the_backlog_over_the_static_rotation(monkeypatch) -> None:
    """An evidence-backed focus must win over a generic rotation entry."""
    module = _load()
    monkeypatch.setattr(module, "EVOLUTION_BACKLOG", str(BACKLOG))
    topics = module.evolution_topics()
    assert topics
    # The best proposal (highest priority) must be chosen first.
    assert module.choose_topic(0, set()) == topics[0]
    # A taken slug is skipped in favour of the next real one.
    taken = {module._slug(topics[0])}
    assert module.choose_topic(0, taken) == topics[1]


def test_choose_topic_falls_back_when_the_backlog_is_absent(monkeypatch) -> None:
    """The backlog is an optimisation, never a dependency."""
    module = _load()
    monkeypatch.setattr(module, "EVOLUTION_BACKLOG", "/nonexistent/backlog.jsonl")
    assert module.evolution_topics() == []
    assert module.choose_topic(0, set()) in module.TOPICS


def test_evolution_backlog_generator_is_reproducible(tmp_path) -> None:
    """The committed snapshot must not churn: random ids would rewrite it."""
    gen = ROOT / "scripts" / "generate_evolution_backlog.py"
    assert gen.is_file()
    outs = []
    for i in range(2):
        out = tmp_path / f"run{i}.jsonl"
        proc = subprocess.run(
            [sys.executable, str(gen), "--out", str(out)],
            capture_output=True,
            text=True,
            cwd=str(ROOT),
            timeout=120,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        outs.append(out.read_bytes())
    assert outs[0] == outs[1], "the generator must be deterministic"


def test_generator_does_not_touch_the_real_backlog(tmp_path) -> None:
    """Regression: the evolution store appended to its own backlog.jsonl.

    `--out` only moved the snapshot main() writes; the agent's ProposalStore
    still wrote store_dir/backlog.jsonl, so pointing --out at a temp file (as
    the reproducibility test does) still mutated the committed backlog and grew
    it by one cycle per run. The generator must write exactly the requested
    path and nothing else.
    """
    gen = ROOT / "scripts" / "generate_evolution_backlog.py"
    real = ROOT / "genesis_v5" / "data" / "evolution" / "backlog.jsonl"
    before = real.read_bytes()

    out = tmp_path / "elsewhere.jsonl"
    proc = subprocess.run(
        [sys.executable, str(gen), "--out", str(out)],
        capture_output=True,
        text=True,
        cwd=str(ROOT),
        timeout=120,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr

    assert real.read_bytes() == before, "the committed backlog was modified"
    assert out.is_file(), "the requested output was not written"
    # A snapshot, not an append log: one cycle, one line.
    assert len(out.read_text(encoding="utf-8").strip().splitlines()) == 1
    # The store's own file must not appear next to the requested output either.
    assert not (tmp_path / "backlog.jsonl").exists()


def test_main_stops_at_the_wall_clock_ceiling(monkeypatch) -> None:
    """``RUN_SECONDS`` must end the continuous loop, not just appear in a log.

    ``self-improve.yml`` holds a runner for a bounded time, so a loop that
    ignored its own ceiling would run until the job was killed. Trip the
    ceiling with a fake clock and pin that ``main`` returns at it.
    """
    from types import SimpleNamespace

    module = _load()
    monkeypatch.setattr(module, "API_KEY", "sk-oh-test")
    monkeypatch.setattr(module, "GITHUB_TOKEN", "gh-test")
    monkeypatch.setattr(module, "check_openhands_credentials", lambda: (True, "ok"))
    monkeypatch.setattr(module, "RUN_SECONDS", 3)
    monkeypatch.setattr(module, "CYCLE_INTERVAL_SECONDS", 10)
    monkeypatch.setattr(module, "APPROVAL_TICK_SECONDS", 1)

    clock = {"t": 0.0}
    slept: list[float] = []

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        clock["t"] += seconds

    monkeypatch.setattr(
        module,
        "time",
        SimpleNamespace(
            monotonic=lambda: clock["t"],
            time=lambda: 0.0,
            sleep=sleep,
        ),
    )
    monkeypatch.setattr(module, "_notify", lambda *a, **k: None)
    monkeypatch.setattr(module, "_safe_process_approvals", lambda: None)
    monkeypatch.setattr(module, "_requeue_stuck_orders", lambda: None)
    # A handled work order means no autonomous cycle is started.
    monkeypatch.setattr(module, "_safe_process_work_orders", lambda: 1)
    monkeypatch.setattr(
        module,
        "run_cycle",
        lambda index: (_ for _ in ()).throw(AssertionError("must not run")),
    )

    assert module.main() == 0
    assert clock["t"] >= 3, "the loop must run up to its ceiling"
    assert clock["t"] <= 3 + 1 + 1e-9, "the loop must not overshoot the ceiling"
    assert slept and all(0 < seconds <= 1 for seconds in slept)


def _fake_time(monkeypatch, module):
    from types import SimpleNamespace

    clock = {"t": 0.0}
    slept: list[float] = []

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        clock["t"] += seconds

    monkeypatch.setattr(
        module,
        "time",
        SimpleNamespace(time=lambda: clock["t"], sleep=sleep),
    )
    return clock, slept


def test_poll_until_ready_stops_at_its_wall_clock_ceiling(monkeypatch) -> None:
    """A start-task that never becomes ready must not block past POLL_TIMEOUT_SECONDS."""
    module = _load()
    monkeypatch.setattr(module, "POLL_TIMEOUT_SECONDS", 10)
    monkeypatch.setattr(module, "POLL_SECONDS", 3)
    monkeypatch.setattr(module, "_safe_process_approvals", lambda: None)
    monkeypatch.setattr(module, "_api", lambda *a, **k: {"status": "RUNNING"})
    clock, slept = _fake_time(monkeypatch, module)

    assert module.poll_until_ready({"id": "task-1"}) is None
    assert clock["t"] >= 10, "the poll must run up to its ceiling"
    assert clock["t"] <= 10 + 3, "at most one poll interval of overshoot"
    assert slept and all(seconds == 3 for seconds in slept)


def test_a_failed_start_reports_why_it_failed(monkeypatch) -> None:
    """A bare "ERROR" hid a usage limit; the owner must see the API's reason."""
    module = _load()
    monkeypatch.setattr(module, "POLL_TIMEOUT_SECONDS", 10)
    monkeypatch.setattr(module, "POLL_SECONDS", 3)
    monkeypatch.setattr(module, "_safe_process_approvals", lambda: None)
    monkeypatch.setattr(
        module,
        "_api",
        lambda *a, **k: {
            "status": "ERROR",
            "detail": "Usage limit reached. Request a quota increase at /settings/quota",
        },
    )
    logs: list[str] = []
    notices: list[str] = []
    monkeypatch.setattr(module, "_log", logs.append)
    monkeypatch.setattr(module, "_notify", notices.append)
    _fake_time(monkeypatch, module)

    assert module.poll_until_ready({"id": "task-1"}) is None
    assert any("Usage limit reached" in line for line in logs), logs
    assert any("Usage limit reached" in notice for notice in notices), notices


def test_wait_until_finished_stops_at_its_wall_clock_ceiling(monkeypatch) -> None:
    """A conversation that never finishes must not block past RUN_TIMEOUT_SECONDS."""
    module = _load()
    monkeypatch.setattr(module, "RUN_TIMEOUT_SECONDS", 10)
    monkeypatch.setattr(module, "POLL_SECONDS", 3)
    monkeypatch.setattr(module, "_safe_process_approvals", lambda: None)
    monkeypatch.setattr(module, "_conversation", lambda app_id: {"execution_status": "running"})
    clock, slept = _fake_time(monkeypatch, module)

    assert module.wait_until_finished("app1") is False
    assert clock["t"] >= 10, "the wait must run up to its ceiling"
    assert clock["t"] <= 10 + 3, "at most one poll interval of overshoot"
    assert slept and all(seconds == 3 for seconds in slept)

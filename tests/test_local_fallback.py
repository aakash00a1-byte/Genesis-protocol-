"""The quota-independent fallback: a patch from the repo's own providers.

OpenHands Cloud quota is per account, so no amount of integration inside the
sandbox buys more of it. When the cloud refuses to start a conversation, the
loop now asks one of the repo's own providers for a unified diff and puts that
diff through the *same* gate: ``_verify_patch`` re-runs the suite in a scratch
worktree, ``land_pr`` opens the PR, and the owner still has to approve.

What these tests pin down:
* the parser reads only a real diff, from a fenced block or a bare answer;
* a fallback patch may not touch CI, git internals, credentials, or paths that
  escape the repo, because a fallback model must not rewrite its own judge;
* the fallback is off unless the workflow asks for it, so no test can reach a
  live provider;
* a transient capacity failure uses the fallback, and a fallback that yields
  nothing requeues the order instead of burning it.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from genesis_protocol.local_agent import (  # noqa: E402
    LocalAgentUnavailable,
    PatchDraft,
    build_messages,
    context_files,
    extract_patch,
    patch_problems,
    propose_patch,
    touched_paths,
)

_SECRET = "test-webhook-secret"

CLEAN_PATCH = """diff --git a/genesis_protocol/updates/work_orders.py b/genesis_protocol/updates/work_orders.py
--- a/genesis_protocol/updates/work_orders.py
+++ b/genesis_protocol/updates/work_orders.py
@@ -1,3 +1,3 @@
 def render():
-    return "old"
+    return "new"
"""


def _load_loop():
    spec = importlib.util.spec_from_file_location("self_improve_local", ROOT / "scripts" / "self_improve.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --------------------------------------------------------------------------
# Reading the model's answer
# --------------------------------------------------------------------------
def test_a_fenced_diff_is_read():
    assert extract_patch(f"Here you go:\n```diff\n{CLEAN_PATCH}```\n").startswith("diff --git")


def test_a_bare_diff_is_read():
    assert extract_patch(CLEAN_PATCH) == CLEAN_PATCH.strip()


def test_prose_without_a_diff_is_not_a_patch():
    assert extract_patch("I could not do that safely. NONE") is None
    assert extract_patch("") is None


def test_touched_paths_come_from_the_headers():
    assert touched_paths(CLEAN_PATCH) == ["genesis_protocol/updates/work_orders.py"]


# --------------------------------------------------------------------------
# What the fallback refuses to touch
# --------------------------------------------------------------------------
def test_a_clean_patch_has_no_problems():
    assert patch_problems(CLEAN_PATCH) == []


@pytest.mark.parametrize(
    "path",
    [
        ".github/workflows/self-improve.yml",
        ".github/workflows/ci.yml",
        ".git/config",
        ".env",
        "deploy/id_rsa",
        "certs/server.pem",
        "secrets.json",
    ],
)
def test_ci_git_and_credentials_are_refused(path):
    patch = f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -1 +1 @@\n-x\n+y\n"
    assert patch_problems(patch), path


@pytest.mark.parametrize("path", ["../outside.py", "/etc/passwd", "a/../../b.py"])
def test_paths_that_escape_the_repo_are_refused(path):
    patch = f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -1 +1 @@\n-x\n+y\n"
    assert patch_problems(patch), path


def test_a_huge_patch_is_refused():
    patch = CLEAN_PATCH + "+" + "x" * 70_000 + "\n"
    assert any("bytes" in problem for problem in patch_problems(patch))


def test_a_patch_that_names_no_file_is_refused():
    assert patch_problems("diff --git\njust prose\n")


# --------------------------------------------------------------------------
# The prompt
# --------------------------------------------------------------------------
def test_the_prompt_carries_the_order_and_the_named_file(tmp_path):
    (tmp_path / "genesis_protocol").mkdir()
    target = tmp_path / "genesis_protocol" / "updates.py"
    target.write_text("VALUE = 1\n", encoding="utf-8")

    messages = build_messages("genesis_protocol/updates.py me VALUE 2 karo", tmp_path)

    assert messages[0]["role"] == "system"
    assert "unified diff" in messages[0]["content"]
    assert "VALUE 2 karo" in messages[1]["content"]
    assert "VALUE = 1" in messages[1]["content"], "the named file must be quoted back"


def test_context_only_includes_files_that_exist(tmp_path):
    assert context_files("missing.py ko fix karo", tmp_path) == {}


def test_a_missing_provider_is_not_a_silent_success(monkeypatch):
    def _boom(messages):
        raise LocalAgentUnavailable("no LLM provider is configured")

    with pytest.raises(LocalAgentUnavailable):
        propose_patch("fix karo", repo_root=ROOT, call=_boom)


def test_an_unsafe_patch_raises_instead_of_returning():
    def _answer(messages):
        return "```diff\ndiff --git a/.github/workflows/ci.yml b/.github/workflows/ci.yml\n--- a/.github/workflows/ci.yml\n+++ b/.github/workflows/ci.yml\n@@ -1 +1 @@\n-x\n+y\n```"

    with pytest.raises(ValueError):
        propose_patch("fix karo", repo_root=ROOT, call=_answer)


def test_a_declined_answer_returns_none():
    assert propose_patch("fix karo", repo_root=ROOT, call=lambda m: ("NONE", "gemini")) is None


# --------------------------------------------------------------------------
# The loop: fallback instead of burning the order
# --------------------------------------------------------------------------
def _queued_order(module, monkeypatch, order):
    # process_work_orders returns early without a key, so a test that does not
    # set one asserts nothing: it passed locally (the dev shell exports the key)
    # and returned 0 in CI.
    monkeypatch.setattr(module, "API_KEY", "test-key")
    monkeypatch.setattr(module, "_space_tasks", lambda: [order])
    patched: list[dict] = []
    monkeypatch.setattr(module, "_space_patch_task", lambda oid, **kw: patched.append({"id": oid, **kw}))
    monkeypatch.setattr(module, "_notify", lambda text, reply_markup=None: None)
    return patched


def test_the_fallback_is_off_unless_the_workflow_asks(monkeypatch):
    module = _load_loop()
    monkeypatch.setattr(module, "LOCAL_FALLBACK", False)
    called: list[str] = []
    monkeypatch.setattr(module, "_propose_local_patch", lambda instruction: called.append(instruction))

    assert module._local_fallback("7", "fix karo") is False
    assert called == [], "a disabled fallback must not reach a provider"


def test_a_transient_start_failure_uses_the_local_patch(monkeypatch):
    """Quota is out, the order still gets a PR from the repo's own provider."""
    module = _load_loop()
    order = {"id": "7", "instruction": "fix the loop", "state": "queued"}
    patched = _queued_order(module, monkeypatch, order)

    monkeypatch.setattr(module, "LOCAL_FALLBACK", True)
    monkeypatch.setattr(module, "_propose_local_patch", lambda instruction: PatchDraft(CLEAN_PATCH, "gemini"))
    monkeypatch.setattr(
        module, "start_conversation_for_work",
        lambda instruction: (setattr(module, "START_DETAIL", "Usage limit reached"), None)[1],
    )
    landed: list[dict] = []
    monkeypatch.setattr(
        module, "_land_verified_patch",
        lambda order_id, instruction, patch, app_id: landed.append(
            {"id": order_id, "app": app_id, "bytes": len(patch)}
        ) or True,
    )
    requeued: list[str] = []
    monkeypatch.setattr(module, "_fail_or_requeue", lambda oid, note: requeued.append(note))

    assert module.process_work_orders() == 1
    assert requeued == [], "a capacity failure must not burn the order"
    assert landed and landed[0]["id"] == "7" and landed[0]["app"] == "local-7"
    assert patched[0] == {"id": "7", "state": "running"}


def test_a_fallback_with_no_patch_requeues_the_order(monkeypatch):
    module = _load_loop()
    order = {"id": "8", "instruction": "fix the loop", "state": "queued"}
    _queued_order(module, monkeypatch, order)

    monkeypatch.setattr(module, "LOCAL_FALLBACK", True)
    monkeypatch.setattr(module, "_propose_local_patch", lambda instruction: None)
    monkeypatch.setattr(
        module, "start_conversation_for_work",
        lambda instruction: (setattr(module, "START_DETAIL", "Usage limit reached"), None)[1],
    )
    requeued: list[str] = []
    monkeypatch.setattr(module, "_fail_or_requeue", lambda oid, note: requeued.append(note))

    assert module.process_work_orders() == 1
    assert requeued == ["could not start agent"], "the order must go back to queued"


def test_a_non_capacity_failure_does_not_use_the_fallback(monkeypatch):
    """A broken credential is not a reason to ask a different model."""
    module = _load_loop()
    order = {"id": "9", "instruction": "fix the loop", "state": "queued"}
    _queued_order(module, monkeypatch, order)

    monkeypatch.setattr(module, "LOCAL_FALLBACK", True)
    called: list[str] = []
    monkeypatch.setattr(module, "_propose_local_patch", lambda instruction: called.append(instruction))
    monkeypatch.setattr(
        module, "start_conversation_for_work",
        lambda instruction: (setattr(module, "START_DETAIL", "401 Unauthorized"), None)[1],
    )
    monkeypatch.setattr(module, "_fail_or_requeue", lambda oid, note: None)

    module.process_work_orders()
    assert called == []


# --------------------------------------------------------------------------
# The bridge: Actions has no keys, the Space does
# --------------------------------------------------------------------------
def test_the_space_proposes_the_patch_when_it_has_the_keys(monkeypatch):
    """The loop's only provider is a quota-bound cloud, so ask the Space."""
    module = _load_loop()
    calls: list[tuple[str, dict]] = []

    def _send(method, path, payload=None, timeout=20):
        calls.append((path, payload or {}))
        return json.dumps({"ok": True, "patch": CLEAN_PATCH, "provider": "gemini"}).encode()

    monkeypatch.setattr(module, "_space_send", _send)

    draft = module._propose_local_patch("fix karo")

    assert calls and calls[0][0] == "/api/agent/propose-patch"
    assert calls[0][1]["instruction"] == "fix karo"
    assert draft.patch == CLEAN_PATCH and draft.provider == "gemini"


def test_a_declining_space_does_not_fall_through_to_a_live_provider(monkeypatch):
    module = _load_loop()
    monkeypatch.setattr(
        module, "_space_send",
        lambda *a, **k: json.dumps({"ok": False, "error": "model declined"}).encode(),
    )
    reached: list[str] = []
    monkeypatch.setattr(
        "genesis_protocol.local_agent.propose_patch",
        lambda instruction, repo_root=".": reached.append(instruction),
    )

    assert module._propose_local_patch("fix karo") is None
    assert reached == [], "the Space answered; there is nothing else to ask"


def test_the_space_endpoint_is_owner_only_and_writes_nothing(monkeypatch):
    """The endpoint returns a diff. It must refuse an unauthenticated caller."""
    import web.app as appmod

    monkeypatch.delenv("TELEGRAM_WEBHOOK_SECRET", raising=False)
    client = appmod.app.test_client()
    resp = client.post("/api/agent/propose-patch", json={"instruction": "fix karo"})
    assert resp.status_code == 401, resp.data[:200]


def test_the_space_endpoint_requires_an_instruction(monkeypatch):
    import web.app as appmod

    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", _SECRET)
    client = appmod.app.test_client()
    resp = client.post(
        "/api/agent/propose-patch", json={},
        headers={"X-Telegram-Bot-Api-Secret-Token": _SECRET},
    )
    assert resp.status_code == 400, resp.data[:200]


def test_a_symlink_out_of_the_repo_is_not_read(tmp_path):
    """The walk sees a real path; a symlink can still point outside."""
    (tmp_path / "repo").mkdir()
    outside = tmp_path / "outside.py"
    outside.write_text("SECRET = 1\n", encoding="utf-8")
    (tmp_path / "repo" / "inside.py").symlink_to(outside)

    assert context_files("inside.py ko padho", tmp_path / "repo") == {}


def test_the_refusal_does_not_echo_the_exception(monkeypatch):
    """An unsafe-patch answer must explain the rule, not leak the internals."""
    import web.app as appmod
    import genesis_protocol.local_agent as local_agent

    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", _SECRET)

    def _refuse(instruction, repo_root="."):
        raise ValueError("path escapes the repo: /etc/passwd")

    monkeypatch.setattr(local_agent, "propose_patch", _refuse)
    client = appmod.app.test_client()
    resp = client.post(
        "/api/agent/propose-patch",
        json={"instruction": "fix karo"},
        headers={"X-Telegram-Bot-Api-Secret-Token": _SECRET},
    )

    assert resp.status_code == 422
    body = resp.get_json()
    assert body["error"] == "unsafe patch"
    assert "/etc/passwd" not in resp.get_data(as_text=True), "no internal detail may leave"


def test_a_fallback_patch_that_does_not_apply_does_not_blame_main(monkeypatch):
    """A free-tier model guesses line numbers; the owner must hear the truth."""
    module = _load_loop()
    notes: list[str] = []
    monkeypatch.setattr(module, "_notify", lambda text, reply_markup=None: notes.append(text))
    monkeypatch.setattr(module, "_git", lambda *a: None)
    failed = type("R", (), {"returncode": 1, "stderr": "hunk FAILED"})
    monkeypatch.setattr(module, "_apply_patch_file", lambda path: failed())

    assert module.land_pr("diff\n", "order", "local-7") is None
    assert notes and "Local patch" in notes[0]
    assert "/do" not in notes[0], "a fallback patch is not an old-main problem"

    notes.clear()
    assert module.land_pr("diff\n", "order", "cloud-app-id") is None
    assert notes and "older main" in notes[0], "the cloud wording must not change"

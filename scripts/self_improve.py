#!/usr/bin/env python3
"""Give the Genesis agent a continuous job: keep improving the Genesis repo.

A long-running loop (like the Telegram relay) that, every cycle, starts ONE
OpenHands Cloud conversation to make a single small, safe change on its own
branch. Because the agent sandbox has a read-only GitHub credential, this
harness lands the result: it pulls the agent's commit out of the sandbox,
applies it on a fresh branch, pushes, and opens a pull request. It then sends a
Telegram notification with the PR link.

It deliberately does NOT merge. A human reviews the PR and merges it; the merge
then triggers the normal auto-deploy workflow. Nothing reaches production
without a review gate.

Env:
  OPENHANDS_API_KEY            required; OpenHands Cloud API key
  GITHUB_TOKEN                 required to push branches / open PRs
  SELF_IMPROVE_REPO            default aakash00a1-byte/Genesis-protocol-
  SELF_IMPROVE_BRANCH          default main
  SELF_IMPROVE_MODEL           optional; OpenHands LLM model override
  SELF_IMPROVE_INTERVAL_SECONDS default 2700 (one improvement every 45 min)
  SELF_IMPROVE_RUN_SECONDS     default 19800 (the loop runs ~5h30m, like relay)
  SELF_IMPROVE_MAX_OPEN_PRS    default 5 (pause when this many agent PRs await)
  TELEGRAM_BOT_TOKEN / TELEGRAM_ADMIN_ID   optional; send progress pings
  OH_BASE_URL                  default https://app.all-hands.dev

Flags:
  --once      run exactly one cycle and exit (for manual/test runs)
  --dry-run   print the task prompt and exit without touching the network
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime

# The approval package (genesis_protocol) lives at the repository root. When
# this file runs as `python3 scripts/self_improve.py`, Python puts scripts/ on
# sys.path, not the root, so the package would not import. Add the root.
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
# This file's own directory, so the verification gate next to it imports whether
# the harness is run as a script or loaded as a module.
_SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

BASE_URL = os.environ.get("OH_BASE_URL", "https://app.all-hands.dev").rstrip("/")
API_KEY = os.environ.get("OPENHANDS_API_KEY", "").strip()
REPO = os.environ.get("SELF_IMPROVE_REPO", "aakash00a1-byte/Genesis-protocol-").strip()
BRANCH = os.environ.get("SELF_IMPROVE_BRANCH", "main").strip()
MODEL = os.environ.get("SELF_IMPROVE_MODEL", "").strip()
GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "").strip()
# A token allowed to merge. The sandbox token above is read-only; the owner's
# write token arrives here (AGENT_GH_TOKEN) and is used only to land an
# approved update. Absent, approval replies say so instead of failing silently.
GH_MERGE_TOKEN = os.environ.get("GH_MERGE_TOKEN", "").strip()
HF_SPACE_URL = os.environ.get(
    "HF_SPACE_URL", "https://genesisno-genesis-automaton.hf.space"
).rstrip("/")
HF_SHARED_SECRET = os.environ.get("TELEGRAM_WEBHOOK_SECRET", "").strip()
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_ADMIN_ID = os.environ.get("TELEGRAM_ADMIN_ID", "").strip()

CYCLE_INTERVAL_SECONDS = int(os.environ.get("SELF_IMPROVE_INTERVAL_SECONDS", "2700"))
RUN_SECONDS = int(os.environ.get("SELF_IMPROVE_RUN_SECONDS", str(5 * 3600 + 30 * 60)))
MAX_OPEN_PRS = int(os.environ.get("SELF_IMPROVE_MAX_OPEN_PRS", "5"))
# How often the loop checks for an owner /approve between cycles, so a decision
# lands within a minute instead of waiting for the next 45-min cycle.
APPROVAL_TICK_SECONDS = int(os.environ.get("SELF_IMPROVE_APPROVAL_TICK_SECONDS", "60"))
# Optional: a backlog written by the Genesis evolution agent
# (genesis_v5/genesis_evolve.py). When present, its highest-priority proposal
# seeds the cycle's focus instead of the static rotation below.
EVOLUTION_BACKLOG = os.environ.get(
    "SELF_IMPROVE_EVOLUTION_BACKLOG", "genesis_v5/data/evolution/backlog.jsonl"
).strip()
POLL_SECONDS = 15
POLL_TIMEOUT_SECONDS = 900
# Set once the first credential rejection is reported, so a revoked key alerts
# the owner a single time per run instead of once per cycle.
_CREDENTIAL_ALERTED = False
# Independent verification of every patch before it is landed (see
# scripts/patch_verification.py). On by default; set to "0" only to fall back to
# the old land-without-verifying behaviour. VERIFY_TEST_COMMAND is what the gate
# re-runs on the patch; empty means the gate has no runner and cannot accept a
# patch while VERIFY_REQUIRE_TESTS is on (fail-closed).
VERIFY_ENABLED = os.environ.get("SELF_IMPROVE_VERIFY", "1").strip() not in ("0", "false", "no")
# When OpenHands Cloud is out of quota, try the repo's own provider chain
# instead of stalling the owner's order. Off unless the workflow asks for it, so
# a test never reaches a live provider.
LOCAL_FALLBACK = os.environ.get("GENESIS_LOCAL_FALLBACK", "0").strip() == "1"
VERIFY_TEST_COMMAND = os.environ.get(
    "SELF_IMPROVE_VERIFY_TESTS", "bash scripts/verify_all.sh"
).strip()
VERIFY_REQUIRE_TESTS = os.environ.get("SELF_IMPROVE_VERIFY_REQUIRE_TESTS", "1").strip() not in ("0", "false", "no")
# The merge gate refuses to merge an agent PR unless its head check-runs are
# green and its body carries evidence bound to that head. On by default.
# A conversation can take a while; the earlier one took ~50 minutes. Allow 45
# minutes per cycle and make it tunable.
RUN_TIMEOUT_SECONDS = int(os.environ.get("SELF_IMPROVE_CYCLE_TIMEOUT_SECONDS", "2700"))

# Rotated by wall-clock so a fresh topic is picked each cycle without state.
TOPICS: list[str] = [
    "harden the Telegram relay (scripts/relay_loop.py): retries, error handling, edge cases",
    "add a missing regression test for a recent fix",
    "improve error messages and logging in scripts/ or web/",
    "fix a bug you can reproduce in the relay or the web app",
    "tighten input validation in web/app.py",
    "improve documentation in AGENTS.md or docs/",
    "reduce duplication across scripts/ and web/",
    "add a missing test for a web/app.py endpoint",
]

TASK = """\
You are working on the Genesis Protocol repository ({repo}), branch {branch}.

Goal: make ONE small, safe, high-value improvement, then STOP. Focus this cycle on:
  {topic}

Be fast and decisive (aim to finish in under 10 minutes):
- Spend at most a few minutes exploring. Do NOT read the whole repository.
- Pick the first small, clear improvement you find in the focus area. One file,
  a handful of lines. Do NOT attempt a large refactor or a new feature.
- Run the focused tests for what you touched, e.g.
  `python3 -m pytest tests/test_relay_loop.py tests/test_workflows_static.py -q`
  and lint with `python3 -m ruff check scripts/ web/`.
- As soon as your change passes, COMMIT it on a new branch and STOP. Do not keep
  exploring or polishing.
- Do NOT merge anything and do NOT push to `{branch}` directly.
- You do NOT have push access and cannot open the pull request; the harness does
  that for you. Do not run `git push`. Just leave one clean commit.

When you are done, report the branch name, the commit sha, and a one-line
summary of what changed and how you verified it.
"""


def _log(msg: str) -> None:
    print(f"[self-improve] {msg}", flush=True)


def _api(method: str, path: str, payload: dict | None = None) -> object:
    url = f"{BASE_URL}{path}"
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(  # noqa: S310 - fixed OpenHands host
        url,
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {API_KEY}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310
            body = resp.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:500]
        raise RuntimeError(f"{method} {path} -> HTTP {exc.code}: {detail}") from exc
    return json.loads(body or b"{}")


def check_openhands_credentials() -> tuple[bool, str]:
    """Preflight the OpenHands key before a run starts.

    A key that is set but rejected fails every cycle with HTTP 401
    ``NoCredentialsError`` on ``POST /api/v1/app-conversations``. That is the
    failure this guard exists for: the loop used to log it once per cycle and
    run for hours producing nothing, so the outage was invisible. We probe a
    read-only endpoint (``GET /api/v1/settings``) instead of starting a real
    conversation, so the check costs nothing and has no side effects.

    Returns ``(ok, reason)``. Never raises.
    """
    if not API_KEY:
        return False, "OPENHANDS_API_KEY is not set"
    req = urllib.request.Request(  # noqa: S310 - fixed OpenHands host
        f"{BASE_URL}/api/v1/settings",
        method="GET",
        headers={"Authorization": f"Bearer {API_KEY}", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310
            resp.read()
        return True, "ok"
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:200]
        if exc.code in (401, 403):
            return False, (
                "the OPENHANDS_API_KEY secret is set but rejected "
                f"(HTTP {exc.code}: {detail}). Rotate the repo secret "
                "OPENHANDS_API_KEY with a valid OpenHands Cloud API key."
            )
        return False, f"OpenHands credential check returned HTTP {exc.code}: {detail}"
    except Exception as exc:  # noqa: BLE001 - a network blip must not crash the run
        return False, f"could not reach OpenHands ({type(exc).__name__}: {str(exc)[:120]})"


def _github(method: str, path: str, payload: dict | None = None) -> object:
    data = json.dumps(payload).encode() if payload is not None else None
    url = path if path.startswith("http") else f"https://api.github.com{path}"
    req = urllib.request.Request(  # noqa: S310 - fixed GitHub host
        url,
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {GITHUB_TOKEN}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310
            body = resp.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:500]
        raise RuntimeError(f"{method} {path} -> HTTP {exc.code}: {detail}") from exc
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        # A transport failure (DNS, TLS, timeout) is not an HTTP answer. Surface
        # it as a RuntimeError so callers fail safe instead of reading a silent
        # None as "nothing to see".
        raise RuntimeError(f"{method} {path} -> {type(exc).__name__}: {exc}") from exc
    return json.loads(body or b"{}")


def _notify(text: str, reply_markup: dict | None = None) -> None:
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_ADMIN_ID:
        return
    payload: dict = {
        "chat_id": TELEGRAM_ADMIN_ID,
        "text": text[:3900],
        "disable_web_page_preview": True,
    }
    if reply_markup:
        payload["reply_markup"] = reply_markup
    try:
        _api_raw(
            f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage",
            payload,
        )
    except Exception as exc:  # noqa: BLE001 - a failed ping must not stop the loop
        _log(f"telegram notify failed: {type(exc).__name__}")


def _credential_alert(reason: str) -> None:
    """Tell the owner, in Telegram, that the loop cannot run.

    The failure that stopped all PR proposals was silent: it lived only in a
    workflow log nobody reads mid-run. A credential problem is actionable by the
    owner alone, so it is pushed to the channel the owner actually watches.
    Fired at most once per process, so a revoked key mid-run alerts once instead
    of every cycle.
    """
    global _CREDENTIAL_ALERTED
    _log(f"CREDENTIALS REJECTED: {reason}")
    if _CREDENTIAL_ALERTED:
        return
    _CREDENTIAL_ALERTED = True
    _notify(
        "🚨 Genesis self-improvement STOPPED: OpenHands credentials are not usable.\n"
        f"{reason[:400]}\n\n"
        "No PRs can be proposed until this is fixed. Rotate the repo secret "
        "OPENHANDS_API_KEY (Settings -> Secrets and variables -> Actions) with a "
        "valid OpenHands Cloud API key, then re-run the workflow."
    )


def _approve_keyboard(pr_number: str) -> dict:
    """Inline buttons for a fresh proposal.

    A tap sends its own command (``/approve <n>``), so the owner never has to
    retype a number — and a client that only forwards the bare command text
    cannot drop the number, because the number rides in the button payload.
    """
    return {
        "inline_keyboard": [
            [
                {"text": f"✅ Approve #{pr_number}", "callback_data": f"approve:{pr_number}"},
                {"text": f"❌ Reject #{pr_number}", "callback_data": f"reject:{pr_number}"},
            ],
            [{"text": "📋 List pending", "callback_data": "list"}],
        ]
    }


def _api_raw(url: str, payload: dict) -> None:
    req = urllib.request.Request(  # noqa: S310 - fixed service hosts
        url,
        data=json.dumps(payload).encode(),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=30):  # noqa: S310
        pass


def start_conversation(topic: str) -> dict:
    payload: dict = {
        "initial_message": {
            "content": [{"type": "text", "text": TASK.format(repo=REPO, branch=BRANCH, topic=topic)}]
        },
        "selected_repository": REPO,
        "selected_branch": BRANCH,
        "title": f"Genesis self-improvement: {topic[:40]}",
    }
    if MODEL:
        payload["llm_model"] = MODEL
    return _api("POST", "/api/v1/app-conversations", payload)  # type: ignore[return-value]


START_DETAIL = ""
TRANSIENT_START_MARKERS = (
    "usage limit",
    "quota",
    "rate limit",
    "too many requests",
    "temporarily",
    "overloaded",
    "429",
    "503",
)


def start_failure_is_transient(detail: str) -> bool:
    """An account limit is not the order's fault: retry it, do not burn it."""
    text = (detail or "").lower()
    return any(marker in text for marker in TRANSIENT_START_MARKERS)


def _conversation(app_id: str) -> dict:
    resp = _api("GET", f"/api/v1/app-conversations?ids={app_id}")
    if isinstance(resp, list):
        return resp[0] if resp else {}
    items = resp.get("items") if isinstance(resp, dict) else None  # type: ignore[union-attr]
    return (items or [resp])[0]


def poll_until_ready(start: dict) -> str | None:
    global START_DETAIL
    START_DETAIL = ""
    app_id = start.get("app_conversation_id")
    if app_id:
        return app_id
    task_id = start.get("id")
    if not task_id:
        _log(f"unexpected start response keys: {sorted(start)}")
        return None
    deadline = time.time() + POLL_TIMEOUT_SECONDS
    while time.time() < deadline:
        time.sleep(POLL_SECONDS)
        _safe_process_approvals()
        try:
            task = _api("GET", f"/api/v1/app-conversations/start-tasks?ids={task_id}")
        except RuntimeError as exc:
            _log(str(exc))
            continue
        if isinstance(task, list):
            item = task[0] if task else {}
        else:
            items = task.get("items") or [task]
            item = items[0] if items else {}
        status = str(item.get("status", "")).upper()
        detail = str(item.get("detail") or "").strip()
        if detail:
            START_DETAIL = detail
        _log(f"start-task: {status or 'unknown'}{f' ({detail[:200]})' if detail else ''}")
        if item.get("app_conversation_id"):
            return item["app_conversation_id"]
        if status in {"ERROR", "FAILED", "CANCELLED"}:
            # A bare "ERROR" sent the owner looking for a code bug when the
            # account had simply hit its usage limit. Say what the API said.
            if detail:
                _notify(f"🧠 Genesis agent could not start a conversation: {detail[:300]}")
            return None
    _log("timed out waiting for the conversation to start")
    return None


def _safe_process_approvals() -> None:
    """process_approvals() that never raises into the caller's control flow."""
    try:
        process_approvals()
    except Exception as exc:  # noqa: BLE001 - an approval hiccup must not stop the loop
        _log(f"approval check failed: {type(exc).__name__}: {str(exc)[:200]}")


def wait_until_finished(app_id: str) -> bool:
    deadline = time.time() + RUN_TIMEOUT_SECONDS
    while time.time() < deadline:
        time.sleep(POLL_SECONDS)
        _safe_process_approvals()  # a decision can land while the agent works
        try:
            conv = _conversation(app_id)
        except RuntimeError as exc:
            _log(str(exc))
            continue
        status = str(conv.get("execution_status", "")).lower()
        if status in {"finished", "error", "stopped"}:
            _log(f"conversation finished: {status}")
            return status == "finished"
    _log("timed out waiting for the conversation to finish")
    return False


def _agent_server(app_id: str) -> tuple[str, str] | None:
    conv = _conversation(app_id)
    key = conv.get("session_api_key")
    url = conv.get("agent_server_url")
    if not url:
        conv_url = conv.get("conversation_url") or ""
        if "/api/conversations" in conv_url:
            url = conv_url.rsplit("/api/conversations", 1)[0]
    if not url or not key:
        return None
    return url.rstrip("/"), key


def _sandbox_bash(base: str, key: str, command: str) -> str:
    req = urllib.request.Request(  # noqa: S310 - sandbox host from the API
        f"{base}/api/bash/execute_bash_command",
        data=json.dumps({"command": command}).encode(),
        method="POST",
        headers={"X-Session-API-Key": key, "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=120) as resp:  # noqa: S310
        return json.loads(resp.read() or b"{}").get("stdout", "")


def _open_pr_commits(base: str, key: str, workdir: str) -> set[str]:
    """Commit SHAs that an open agent PR already carries.

    The sandbox workspace outlives one conversation, so a cycle starts from
    whatever the previous cycle committed. Those commits are not in
    ``origin/<base>``, so ``format-patch origin/<base>..HEAD`` keeps them and
    every PR re-lands the ones before it -- #357-#362 was that, each one a
    superset of the last. A branch that is not on the remote at all is the one
    case ``git rev-list --remotes`` cannot see, so the open PRs are asked too.
    """
    try:
        pulls = _github("GET", f"/repos/{REPO}/pulls?state=open&per_page=100")
    except RuntimeError as exc:
        _log(f"could not list open PRs; the patch may repeat them: {exc}")
        return set()
    shas: set[str] = set()
    for pr in pulls if isinstance(pulls, list) else []:
        ref = str(pr.get("head", {}).get("ref", ""))
        if not ref.startswith("agent/"):
            continue
        try:
            _sandbox_bash(base, key, f"cd {workdir} && git fetch --quiet origin {ref}")
            out = _sandbox_bash(base, key, f"cd {workdir} && git rev-list origin/{ref}")
        except Exception:  # noqa: BLE001 - one unreadable branch must not cost the patch
            continue
        shas.update(out.split())
    return shas


def _unpushed_commits(base: str, key: str, workdir: str, ref: str) -> tuple[list[str], list[str]]:
    """All commits above ``ref``, and the ones no remote branch already holds.

    A squash merge rewrites the SHA, so a cycle's earlier commits stop being
    ancestors of ``origin/<base>`` while their content is on it. Formatting them
    again produced a patch that cannot apply. Everything already pushed lives on
    some ``origin/*`` ref, so ``git rev-list --remotes`` names it exactly.
    """
    commits = _sandbox_bash(
        base, key, f"cd {workdir} && git rev-list --reverse {ref}..HEAD"
    ).split()
    if not commits:
        return [], []
    pushed: set[str] = set()
    try:
        _sandbox_bash(base, key, f"cd {workdir} && git fetch --quiet --prune origin")
        pushed.update(_sandbox_bash(base, key, f"cd {workdir} && git rev-list --remotes").split())
    except Exception as exc:  # noqa: BLE001 - a duplicate beats a lost change
        _log(f"could not read the pushed branches: {type(exc).__name__}")
    pushed |= _open_pr_commits(base, key, workdir)
    return commits, [c for c in commits if c not in pushed]


def get_patch(app_id: str) -> str | None:
    conn = _agent_server(app_id)
    if not conn:
        _log("no sandbox connection info; cannot fetch the patch")
        return None
    base, key = conn
    workdir = f"/workspace/project/{REPO.split('/')[-1]}"
    # The sandbox clones the repository once per conversation, so its local
    # `main` can be older than the branch this patch lands on. Formatting
    # against that stale ref puts commits that are already merged back into the
    # patch, which is how the same change reached main twice (#345-#349).
    ref = f"origin/{BRANCH}"
    try:
        _sandbox_bash(base, key, f"cd {workdir} && git fetch --quiet origin {BRANCH}")
    except Exception as exc:  # noqa: BLE001 - a stale ref is better than no patch
        _log(f"could not refresh the sandbox base: {type(exc).__name__}")
        ref = BRANCH
    try:
        commits, fresh = _unpushed_commits(base, key, workdir, ref)
        if commits and not fresh:
            _log("every commit this cycle made is already on a pushed branch")
            return None
        if fresh and fresh[0] != commits[0]:
            parent = _sandbox_bash(
                base, key, f"cd {workdir} && git rev-parse {fresh[0]}^"
            ).strip()
            if parent:
                ref = parent
        patch = _sandbox_bash(base, key, f"cd {workdir} && git format-patch {ref}..HEAD --stdout")
        if not patch.strip():
            patch = _sandbox_bash(base, key, f"cd {workdir} && git diff {ref}...HEAD")
    except Exception as exc:  # noqa: BLE001
        _log(f"could not read the patch from the sandbox: {type(exc).__name__}")
        return None
    return patch if patch.strip() else None


def _slug(topic: str) -> str:
    keep = "".join(c if c.isalnum() else "-" for c in topic.lower())
    while "--" in keep:
        keep = keep.replace("--", "-")
    return keep.strip("-")[:40].strip("-") or "improve"


def evolution_topics() -> list[str]:
    """Focuses from the Genesis evolution backlog, best first.

    The evolution agent (genesis_v5/genesis_evolve.py) writes a review-gated
    backlog. When it exists, its proposals are a better focus than the static
    rotation. Absent or unreadable, this returns an empty list and the caller
    falls back to TOPICS — the backlog is an optimisation, never a dependency.
    """
    if not EVOLUTION_BACKLOG or not os.path.exists(EVOLUTION_BACKLOG):
        return []
    try:
        with open(EVOLUTION_BACKLOG, encoding="utf-8") as fh:
            records = [json.loads(line) for line in fh if line.strip()]
    except (OSError, json.JSONDecodeError):
        return []
    titles: list[str] = []
    for record in reversed(records):
        proposals = sorted(
            record.get("proposals") or [], key=lambda p: p.get("priority", 0.0), reverse=True
        )
        for proposal in proposals:
            title = str(proposal.get("title", "")).strip()
            if title and title not in titles:
                titles.append(title)
    return titles


def choose_topic(index: int, taken_slugs: set[str] | None = None) -> str:
    """Prefer a real, evidence-backed focus; otherwise rotate the static list.

    Skips focuses whose branch already has an open agent PR, so a re-run does
    not collide with an existing pull request (GitHub rejects that with 422).
    """
    taken = taken_slugs or set()
    candidates = evolution_topics() + [
        TOPICS[(index + i) % len(TOPICS)] for i in range(len(TOPICS))
    ]
    for topic in candidates:
        if topic and _slug(topic) not in taken:
            return topic
    return candidates[0] or TOPICS[index % len(TOPICS)]


def merged_topic_slugs(days: int = 14) -> set[str]:
    """Slugs of topics that already landed on the base branch.

    ``choose_topic`` only knew about open pull requests, so a topic that had
    been merged was free to be proposed again on the next cycle. The agent then
    redid work that was already on ``main`` and the patch carried it a second
    time; the duplicate stack #345-#349 was that, not five separate ideas.
    """
    try:
        pulls = _github(
            "GET",
            f"/repos/{REPO}/pulls?state=closed&sort=updated&direction=desc&per_page=60",
        )
    except RuntimeError as exc:
        _log(f"could not read merged PRs; treating no topic as landed: {exc}")
        return set()
    cutoff = datetime.now(UTC).timestamp() - days * 86400
    slugs: set[str] = set()
    for pr in pulls if isinstance(pulls, list) else []:
        merged_at = str(pr.get("merged_at") or "")
        if not merged_at:
            continue
        try:
            when = datetime.fromisoformat(merged_at.replace("Z", "+00:00")).timestamp()
        except ValueError:
            continue
        if when < cutoff:
            continue
        title = str(pr.get("title", "")).removeprefix("chore(agent): ").strip()
        if title:
            slugs.add(_slug(title))
    return slugs


def _space_headers() -> dict[str, str]:
    headers = {"Accept": "application/json"}
    if HF_SHARED_SECRET:
        headers["X-Telegram-Bot-Api-Secret-Token"] = HF_SHARED_SECRET
    return headers


def _space_get(url: str, timeout: int = 20) -> bytes | None:
    req = urllib.request.Request(url, headers=_space_headers())  # noqa: S310 - fixed host
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
            return resp.read()
    except Exception as exc:  # noqa: BLE001
        _log(f"space GET {url} failed: {type(exc).__name__}: {str(exc)[:120]}")
        return None


def _space_send(method: str, url: str, payload: dict | None = None, timeout: int = 20) -> bytes | None:
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(  # noqa: S310 - fixed host
        url, data=data, method=method, headers=_space_headers()
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
            return resp.read()
    except Exception as exc:  # noqa: BLE001
        _log(f"space {method} {url} failed: {type(exc).__name__}: {str(exc)[:120]}")
        return None


WORK_TASK = """\
You are working on the Genesis Protocol repository ({repo}), branch {branch}.

The repository owner has given you a direct order. Carry it out:

  {instruction}

Rules:
- Do exactly what the order asks — no more. Keep it to the smallest change that
  fully satisfies it. Do NOT start a large refactor or add unrelated features.
- Explore only what you need; do NOT read the whole repository.
- Run the focused tests for what you touched, e.g.
  `python3 -m pytest tests/ -q -k <area>` and `python3 -m ruff check scripts/ web/`.
- As soon as the change passes, COMMIT it on a new branch and STOP.
- Do NOT merge anything and do NOT push to `{branch}`.
- You do NOT have push access and cannot open the pull request; the harness does
  that. Do not run `git push`. Just leave one clean commit.

When you are done, report the branch name, the commit sha, and a one-line
summary of what changed and how you verified it.
"""


def _space_tasks() -> list[dict]:
    raw = _space_get(f"{HF_SPACE_URL}/api/telegram/tasks")
    if raw is None:
        return []
    try:
        payload = json.loads(raw)
    except ValueError:
        return []
    tasks = payload.get("tasks") if isinstance(payload, dict) else None
    return [t for t in tasks if isinstance(t, dict)] if isinstance(tasks, list) else []


def _space_patch_task(order_id: str, **changes) -> None:
    _space_send(
        "PATCH",
        f"{HF_SPACE_URL}/api/telegram/tasks",
        {"id": order_id, **changes},
    )


def _fail_or_requeue(order_id: str, note: str) -> None:
    """A transient start failure keeps the owner's order; a real one fails it.

    Marking the order ``failed`` because the account was out of quota threw the
    owner's ``/do`` away for a reason that fixes itself.
    """
    if start_failure_is_transient(START_DETAIL):
        _space_patch_task(order_id, state="queued", note="waiting for capacity")
        _notify(
            f"⏳ Work order #{order_id} requeued: {START_DETAIL[:200]}\n"
            "It will run on a later cycle."
        )
        return
    _space_patch_task(order_id, state="failed", note=note)
    _notify(f"⚠️ Work order #{order_id}: {note}.")


def _propose_local_patch(instruction: str):
    """Ask for a patch without OpenHands Cloud. Injected in tests.

    The loop runs in Actions with no LLM keys, so the Space -- which holds them --
    is asked first. A local provider chain is the fallback for a checkout that
    does have keys (the dev container, a self-hosted runner).
    """
    from genesis_protocol.local_agent import LocalAgentUnavailable, PatchDraft, propose_patch

    bridged = _space_send(
        "POST", "/api/agent/propose-patch", {"instruction": instruction}, timeout=180
    )
    if bridged is not None:
        try:
            body = json.loads(bridged)
        except Exception:  # noqa: BLE001 - a bad bridge answer is not a crash
            body = {}
        if body.get("ok") and body.get("patch"):
            _log(f"patch from the Space ({body.get('provider') or '?'})")
            return PatchDraft(
                body["patch"], str(body.get("provider") or ""), str(body.get("notes") or "")
            )
        _log(f"Space had no patch: {str(body.get('error'))[:200]}")
        # The Space answered, so there is nothing else to ask: the loop has no
        # keys of its own and must not pretend it can try again.
        return None
    # The bridge itself is unreachable. A checkout that holds provider keys
    # (the dev container, a self-hosted runner) can still try locally.
    return propose_patch(instruction, repo_root=_ROOT)


def _local_fallback(order_id: str, instruction: str) -> bool:
    """Produce the patch without OpenHands Cloud, for when its quota is gone.

    Returns True only when a PR was opened, so the caller can requeue otherwise.
    The patch is a proposal from a free-tier provider: it goes through the same
    verification gate as a cloud patch, and it is never merged without the owner.
    """
    if not LOCAL_FALLBACK:
        _log("local fallback disabled (GENESIS_LOCAL_FALLBACK is not 1)")
        return False
    from genesis_protocol.local_agent import LocalAgentUnavailable

    _notify(
        f"ℹ️ Work order #{order_id}: OpenHands quota par hai — repo ke apne "
        "provider se patch try kar raha hoon."
    )
    try:
        draft = _propose_local_patch(instruction)
    except LocalAgentUnavailable as exc:
        _log(f"local fallback has no provider: {str(exc)[:200]}")
        return False
    except ValueError as exc:
        _log(f"local fallback patch refused: {str(exc)[:300]}")
        _notify(f"🛑 Work order #{order_id}: local patch unsafe, attempt nahi kiya.\n{str(exc)[:300]}")
        return False
    except Exception as exc:  # noqa: BLE001 - a fallback must not kill the loop
        _log(f"local fallback failed: {type(exc).__name__}: {str(exc)[:200]}")
        return False
    if draft is None or not getattr(draft, "patch", ""):
        _log("local fallback produced no patch")
        return False
    _log(
        f"local fallback patch: provider={getattr(draft, 'provider', '?')} "
        f"bytes={len(draft.patch)} notes={getattr(draft, 'notes', '')}"
    )
    return _land_verified_patch(order_id, instruction, draft.patch, f"local-{order_id}")


def _land_verified_patch(order_id: str, instruction: str, patch: str, app_id: str) -> bool:
    """Verify a patch, then land it as a PR. Returns True when a PR exists.

    Shared by the cloud path and the local fallback so a fallback patch meets
    exactly the same gate, with the same words to the owner.
    """
    verdict = _verify_patch(patch)
    if verdict is not None and not verdict.accepted:
        _space_patch_task(
            order_id, state="failed", note="verification rejected the patch"
        )
        _notify(
            f"🛑 Work order #{order_id}: patch verification FAILED, "
            "no PR opened.\n" + "; ".join(verdict.reasons)[:900]
        )
        return False
    pr_url = land_pr(patch, f"owner order: {instruction}", app_id, verification=verdict)
    if not pr_url:
        _space_patch_task(order_id, state="failed", note="could not open PR")
        _notify(f"⚠️ Work order #{order_id}: PR open nahi ho paya.")
        return False
    number = _pr_number(pr_url)
    _space_patch_task(order_id, state="done", pr=pr_url)
    _notify(
        f"🛠️ Work order #{order_id} ready — PR #{number}\n{instruction[:120]}\n\n"
        f"{pr_url}\n\n"
        f"Approve + deploy: /approve {number}\n"
        f"Reject: /reject {number}",
        reply_markup=_approve_keyboard(number),
    )
    return True


def process_work_orders() -> int:
    """Run any queued owner order as an OpenHands conversation, then open a PR.

    Returns the number of orders handled. The order's state is patched on the
    Space so it is not run twice: queued -> running -> done/failed. The PR still
    needs the owner's ``/approve`` before it merges — an order is not a bypass
    of the human gate.
    """
    if not API_KEY:
        return 0
    orders = _space_tasks()
    queued = [o for o in orders if str(o.get("state")) == "queued"]
    if not queued:
        return 0
    handled = 0
    for order in queued:
        order_id = str(order.get("id", "")).strip()
        instruction = str(order.get("instruction", "")).strip()
        if not order_id or not instruction:
            continue
        _space_patch_task(order_id, state="running")
        _log(f"work order #{order_id}: {instruction[:60]}")
        try:
            start = start_conversation_for_work(instruction)
            if start is None:
                # Capacity failures are not the order's fault. Rather than burn
                # it, try the repo's own providers, and requeue if that cannot
                # produce a verified PR either.
                if start_failure_is_transient(START_DETAIL) and _local_fallback(
                    order_id, instruction
                ):
                    handled += 1
                    continue
                _fail_or_requeue(order_id, "could not start agent")
                handled += 1
                continue
            app_id = poll_until_ready(start)
            if not app_id:
                _fail_or_requeue(order_id, "agent did not start")
                handled += 1
                continue
            if not wait_until_finished(app_id):
                _space_patch_task(order_id, state="failed", note="agent did not finish")
                _notify(f"⚠️ Work order #{order_id}: agent finish nahi hua.")
                handled += 1
                continue
            patch = get_patch(app_id)
            if not patch:
                _space_patch_task(order_id, state="failed", note="no change produced")
                _notify(f"🛠️ Work order #{order_id}: koi change nahi bana.")
                handled += 1
                continue
            _land_verified_patch(order_id, instruction, patch, app_id)
            handled += 1
        except Exception as exc:  # noqa: BLE001 - one bad order must not kill the loop
            _log(f"work order #{order_id} failed: {type(exc).__name__}: {str(exc)[:200]}")
            _space_patch_task(order_id, state="failed", note=type(exc).__name__)
            handled += 1
    return handled


def start_conversation_for_work(instruction: str) -> dict | None:
    """Start an OpenHands conversation that carries out the owner's order."""
    payload: dict = {
        "initial_message": {
            "content": [
                {
                    "type": "text",
                    "text": WORK_TASK.format(repo=REPO, branch=BRANCH, instruction=instruction),
                }
            ]
        },
        "selected_repository": REPO,
        "selected_branch": BRANCH,
        "title": f"Genesis work order: {instruction[:40]}",
    }
    if MODEL:
        payload["llm_model"] = MODEL
    try:
        return _api("POST", "/api/v1/app-conversations", payload)  # type: ignore[return-value]
    except RuntimeError as exc:
        _log(f"could not start work conversation: {exc}")
        global START_DETAIL
        START_DETAIL = str(exc)
        return None


def _safe_process_work_orders() -> int:
    try:
        return process_work_orders()
    except Exception as exc:  # noqa: BLE001 - a work-order hiccup must not stop the loop
        _log(f"work order check failed: {type(exc).__name__}: {str(exc)[:200]}")
        return 0


def _requeue_stuck_orders() -> None:
    """Return any order left in ``running`` to ``queued`` at loop start.

    Only one harness runs at a time (the workflow concurrency group guarantees
    it), so a ``running`` order at startup can only be a leftover from a run
    that died mid-agent. Re-queue it instead of stranding it forever.
    """
    for order in _space_tasks():
        if str(order.get("state")) == "running":
            _space_patch_task(str(order.get("id")), state="queued", note="requeued after restart")


def _dispatch_workflow(workflow: str, ref: str, why: str) -> bool:
    """Start a workflow by name, because the token cannot trigger it by event.

    GitHub suppresses the events a workflow creates when it authenticates with
    the default GITHUB_TOKEN (to prevent loops). ``workflow_dispatch`` is the
    documented exception that always creates a run, token or not, so the harness
    asks for a workflow directly instead of relying on ``on: push`` /
    ``on: pull_request``. Returns True when the dispatch was accepted.
    """
    req = urllib.request.Request(  # noqa: S310 - fixed GitHub host
        f"https://api.github.com/repos/{REPO}/actions/workflows/{workflow}/dispatches",
        data=json.dumps({"ref": ref}).encode(),
        method="POST",
        headers={
            "Authorization": f"Bearer {GH_MERGE_TOKEN or GITHUB_TOKEN}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30):  # noqa: S310
            _log(f"{workflow} dispatched for {ref} ({why})")
            return True
    except Exception as exc:  # noqa: BLE001 - a dispatch is best effort
        _log(f"{workflow} dispatch failed for {ref} ({why}): {type(exc).__name__}")
        return False


def _dispatch_deploy() -> None:
    """Explicitly start the HF deploy workflow after a merge."""
    _dispatch_workflow("deploy-space.yml", BRANCH, "after merge")


def _dispatch_ci(ref: str) -> None:
    """Ask CI to run for a branch whose events the token cannot trigger.

    An agent PR opened with the default GITHUB_TOKEN shows no checks at all, so
    a reviewer has nothing to go on. Dispatch CI at the PR head instead.
    """
    _dispatch_workflow("ci.yml", ref, "agent PR opened")


def _transport():
    """Build the approval transport, or None when no merge token is set.

    Imported lazily so the harness keeps working without the package on the
    path (it is stdlib-only by design).
    """
    if not GH_MERGE_TOKEN:
        return None
    try:
        from genesis_protocol.updates.github_prs import GitHubPRTransport

        # The verification gate is not configurable here on purpose: CI, the
        # evidence record and every commit signature are always checked. There
        # is no environment variable that can switch them off.
        return GitHubPRTransport(
            REPO,
            GH_MERGE_TOKEN,
            on_merged=lambda _item: _dispatch_deploy(),
        )
    except Exception as exc:  # noqa: BLE001
        _log(f"approval transport unavailable: {type(exc).__name__}")
        return None


def _incoming_commands() -> list[str]:
    """Owner commands parked by the Space webhook, without consuming them.

    The webhook routes ``/approve``-style text to the command queue and the
    harness owns that queue: it reads here, acts, then clears. The reply queue
    is untouched (the relay still delivers ordinary replies).
    """
    raw = _space_get(f"{HF_SPACE_URL}/api/telegram/commands")
    if raw is None:
        _log("command queue unreachable; will retry next tick")
        return []
    try:
        payload = json.loads(raw)
    except ValueError:
        _log("command queue returned non-JSON; ignoring")
        return []
    commands = payload.get("commands") if isinstance(payload, dict) else None
    if not isinstance(commands, list):
        return []
    return [
        entry["text"]
        for entry in commands
        if isinstance(entry, dict) and isinstance(entry.get("text"), str)
    ]


def _clear_commands() -> None:
    req = urllib.request.Request(  # noqa: S310 - fixed host
        f"{HF_SPACE_URL}/api/telegram/commands",
        method="DELETE",
        headers=_space_headers(),
    )
    try:
        urllib.request.urlopen(req, timeout=20).read()  # noqa: S310
    except Exception:  # noqa: BLE001
        pass


NO_UPDATE_REPLY = "Koi pending update nahi hai."


def _work_order_state() -> str:
    """The owner's /do queue, rendered exactly as /tasks renders it.

    ``/approve`` only looks at pull requests, so an owner who sent ``/do`` and
    then ``/approve`` was told "nothing pending" and had no way to see that the
    order existed, or that it had failed.
    """
    try:
        from genesis_protocol.updates import render_work_orders, work_orders_from_payload
    except Exception:  # noqa: BLE001 - a missing package must not break approvals
        return ""
    return render_work_orders(work_orders_from_payload(_space_tasks()))


def process_approvals() -> None:
    """Apply any ``/approve`` or ``/reject`` the owner has sent.

    Reads the command queue, and for each command merges the matching agent PR
    (the push + deploy) or closes it, then replies so the owner knows the
    outcome. The queue is cleared only after every command has been handled, so
    a crash mid-run does not drop an approval.
    """
    texts = _incoming_commands()
    if not texts:
        return
    _log(f"{len(texts)} owner command(s) pending")
    try:
        from genesis_protocol.updates import handle_command, parse_command
    except Exception as exc:  # noqa: BLE001
        _log(f"approval package unavailable: {type(exc).__name__}: {str(exc)[:160]}")
        return

    transport = _transport()
    for text in texts:
        if transport is None:
            if parse_command(text) is not None:
                _notify(
                    "⚠️ Approval ke liye merge token nahi mila. "
                    "Repo secret AGENT_GH_TOKEN set karo "
                    "(fine-grained PAT: Contents + Pull requests = write)."
                )
            continue
        reply = handle_command(text, transport)
        if reply is not None:
            if reply.strip() == NO_UPDATE_REPLY:
                queue_state = _work_order_state()
                if queue_state:
                    reply = f"{reply}\n\n{queue_state}"
            _log(f"approval: {text[:40]} -> {reply.splitlines()[0]}")
            _notify(reply)
    _clear_commands()


def _apply_patch_file(patch_file: str) -> subprocess.CompletedProcess:
    """Apply a patch, falling back to a three-way merge.

    The agent works for half an hour; other merges reach main in that time. A
    plain apply then fails on context that moved even though the change itself
    is fine, so retry with ``--3way``, which merges against the patch's own
    pre-image blobs.
    """
    first = _git("apply", "--index", "--whitespace=nowarn", patch_file)
    if first.returncode == 0:
        return first
    second = _git("apply", "--index", "--3way", "--whitespace=nowarn", patch_file)
    if second.returncode == 0:
        return second
    second.stderr = (first.stderr or "").strip() + "\n" + (second.stderr or "").strip()
    return second


def _git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args], capture_output=True, text=True, cwd=os.getcwd()
    )


def _can_merge(pr: dict) -> bool:
    """False only when GitHub says the PR cannot merge (e.g. conflicts)."""
    if pr.get("mergeable") is False:
        return False
    return str(pr.get("mergeable_state", "")).lower() != "dirty"


def open_agent_prs() -> list[dict]:
    """Open ``agent/`` PRs that can still merge, i.e. that still occupy a slot.

    A PR with conflicts (``mergeable=false`` / ``mergeable_state=dirty``) can
    never be merged as-is, so counting it would let one stuck PR block every
    future cycle. The list endpoint omits mergeability, so it is read per PR
    only when missing; if that read fails the PR is kept in the count.
    """
    prs = _github("GET", f"/repos/{REPO}/pulls?state=open&per_page=100")
    if not isinstance(prs, list):
        # An unexpected body (an error object, a proxy page) means we do NOT
        # know the open-PR count. Treat it as full capacity so the caller skips
        # new work rather than opening a PR past the review cap.
        raise RuntimeError(
            f"unexpected /pulls response: {type(prs).__name__}"
        )
    agent_prs = [
        p for p in prs if str(p.get("head", {}).get("ref", "")).startswith("agent/")
    ]
    for pr in agent_prs:
        if "mergeable" in pr and "mergeable_state" in pr:
            continue
        number = pr.get("number")
        if not number:
            continue
        try:
            detail = _github("GET", f"/repos/{REPO}/pulls/{number}")
        except RuntimeError as exc:
            _log(f"could not read mergeability of PR #{number}: {exc}")
            continue
        if isinstance(detail, dict):
            pr["mergeable"] = detail.get("mergeable")
            pr["mergeable_state"] = detail.get("mergeable_state")
    return [p for p in agent_prs if _can_merge(p)]


class _RejectedVerdict:
    """A verdict shape used when the gate itself cannot be loaded.

    It mirrors the fields the caller and ``land_pr`` read, so a gate failure
    blocks the patch through the normal path instead of raising.
    """

    def __init__(self, reason: str) -> None:
        self.accepted = False
        self.reasons = [reason]
        self.landed_sha = ""
        self.patch_sha = ""
        self.changed_paths: list[str] = []
        self.path_violations: list[str] = []
        self.secret_findings: list[str] = []
        self.tests_run = False
        self.tests_passed = False
        self.verifier_passed = None
        self.verifier_score = None

    def evidence_block(self) -> str:
        return "### Independent verification (Genesis gate)\n\n- gate unavailable\n"


def _verify_patch(patch: str):
    """Run the independent gate on a patch. Returns a verdict, or None.

    ``None`` means verification was deliberately disabled by config. Every
    other outcome — including a gate that will not load — returns a verdict
    with ``accepted=False``, so the caller blocks rather than lands unverified.
    """
    if not VERIFY_ENABLED:
        _log("patch verification disabled by SELF_IMPROVE_VERIFY")
        return None
    try:
        from patch_verification import verify_patch
    except Exception as exc:  # noqa: BLE001 - fail closed: no gate, no landing
        _log(f"verification gate unavailable: {type(exc).__name__}: {str(exc)[:160]}")
        return _RejectedVerdict(f"verification gate unavailable: {type(exc).__name__}")
    return verify_patch(
        patch,
        repo_root=_ROOT,
        base_ref=f"origin/{BRANCH}",
        test_command=VERIFY_TEST_COMMAND or None,
        require_tests=VERIFY_REQUIRE_TESTS,
    )


def _working_tree_changes() -> tuple[dict[str, bytes], list[str]]:
    """Added/modified file bytes and deleted paths, against ``origin/<BRANCH>``."""
    additions: dict[str, bytes] = {}
    deletions: list[str] = []
    diff = _git("diff", "--name-status", f"origin/{BRANCH}")
    for line in diff.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        status = parts[0][:1]
        if status == "D":
            deletions.append(parts[1])
            continue
        if status == "R" and len(parts) >= 3:
            deletions.append(parts[1])
        path = parts[-1]
        with open(os.path.join(_ROOT, path), "rb") as fh:
            additions[path] = fh.read()
    return additions, deletions


def _land_signed(branch: str, topic: str, app_id: str) -> str | None:
    """Land the applied patch as one GitHub-signed commit.

    A ``git push`` lands an unsigned commit and the merge gate refuses an
    unsigned head; this repository has no signing key, so every agent PR used to
    be unmergeable. ``createCommitOnBranch`` is signed by GitHub itself.
    """
    try:
        from genesis_protocol.evolution.signed_landing import land_signed
    except Exception as exc:  # noqa: BLE001 - no signer, no landing
        _log(f"signed landing unavailable: {type(exc).__name__}")
        return None

    additions, deletions = _working_tree_changes()
    if not additions and not deletions:
        _log("the patch changed nothing; not landing")
        return None
    base = _git("rev-parse", f"origin/{BRANCH}")
    if base.returncode != 0:
        _log("cannot read the base sha; not landing")
        return None
    try:
        return land_signed(
            repo=REPO,
            branch=branch,
            base_sha=base.stdout.strip(),
            headline=f"chore(agent): {topic}",
            body=(
                f"Proposed by the Genesis self-improvement agent (OpenHands conversation "
                f"{app_id}); landed by the harness for human review.\n\n"
                "Co-authored-by: openhands <openhands@all-hands.dev>"
            ),
            additions=additions,
            deletions=deletions,
            http=_github,
        )
    except Exception as exc:  # noqa: BLE001 - a failed landing is not a crash
        _log(f"signed landing failed: {type(exc).__name__}: {str(exc)[:200]}")
        return None


def land_pr(patch: str, topic: str, app_id: str, verification=None) -> str | None:
    branch = f"agent/self-improve-{_slug(topic)}"
    _git("checkout", "-B", branch, f"origin/{BRANCH}")
    patch_file = "/tmp/agent.patch"
    with open(patch_file, "w") as fh:
        fh.write(patch)
    applied = _apply_patch_file(patch_file)
    if applied.returncode != 0:
        _log(f"patch did not apply cleanly: {applied.stderr.strip()[:300]}")
        if str(app_id).startswith("local-"):
            # A fallback model guesses line numbers; a cloud agent edits the
            # checkout. Telling the owner to "re-send /do" would be a lie here.
            _notify(
                "🛑 Local patch current main par apply nahi hua — kuch change nahi hua.\n"
                "Free-tier model ne line numbers galat diye. Order wapas queue mein hai; "
                "quota aane par OpenHands try karega."
            )
        else:
            _notify(
                "🛑 patch did not apply to current main.\n"
                f"{(applied.stderr or '').strip()[:300]}\n"
                "The work order was cut from an older main; re-send /do to retry on the current tree."
            )
        return None
    landed = _land_signed(branch, topic, app_id)
    if landed is None:
        return None
    # Bind the verification evidence to the commit that actually landed, so the
    # PR body names a SHA a reviewer can check out.
    if verification is not None:
        verification.landed_sha = landed
    evidence = verification.evidence_block() if verification is not None else ""
    body = (
        f"## Agent-proposed improvement\n\n**Focus:** {topic}\n\n"
        f"Proposed by the Genesis self-improvement agent (OpenHands conversation `{app_id}`). "
        "The agent sandbox has a read-only GitHub credential, so the harness landed the commit.\n\n"
        f"{evidence}\n"
        "### Review gate\nThis PR is intentionally **not** merged. Merging it triggers "
        "`.github/workflows/deploy-space.yml`, which mirrors `main` to the live HF Space.\n\n"
        "---\n_This pull request was created by an AI agent (OpenHands) on behalf of the repository owner._"
    )
    # Refuse to open a PR that cannot ever show green CI. A push made with the
    # workflow's own token is attributed to github-actions[bot], and GitHub
    # parks that actor's pull_request runs at action_required with 0 jobs.
    try:
        from genesis_protocol.evolution.ci_health import preflight_identity
    except Exception as exc:  # noqa: BLE001
        _log(f"identity preflight unavailable: {type(exc).__name__}")
        preflight_identity = None
    if preflight_identity is not None:
        try:
            actor = _github("GET", "/user")
            actor_login = actor.get("login", "") if isinstance(actor, dict) else ""
        except Exception as exc:  # noqa: BLE001
            # No evidence about the identity: warn and continue. Only a
            # positively identified held identity blocks.
            _log(f"could not read the authenticated actor: {type(exc).__name__}")
            actor_login = ""
        pre = preflight_identity(actor_login, repo=REPO, expected_repo=REPO) if actor_login else None
    if pre is not None:
        if not pre.ok:
            _log(f"refusing to open PR as '{actor_login}': {'; '.join(pre.reasons)}")
            _notify(
                "🔒 Genesis agent: not opening a PR that cannot get CI.\n"
                + "\n".join(pre.reasons)
                + "\nSet AGENT_GH_TOKEN to a token whose runs are not held."
            )
            return None
        if pre.needs_validation:
            _log(f"identity '{actor_login}' is unproven: {'; '.join(pre.reasons)}")

    pr = None
    try:
        pr = _github(
            "POST",
            f"/repos/{REPO}/pulls",
            {"title": f"chore(agent): {topic}", "head": branch, "base": BRANCH, "body": body},
        )
    except RuntimeError as exc:
        if "HTTP 422" not in str(exc):
            raise
        # A pull request for this branch already exists (same focus chosen
        # twice). Reuse it instead of crashing the loop.
        existing = _github("GET", f"/repos/{REPO}/pulls?head={REPO.split('/')[0]}:{branch}&state=open")
        if isinstance(existing, list) and existing:
            pr = existing[0]
            # A re-land rewrites the branch, so the evidence recorded when the PR
            # was opened names a commit the branch no longer carries, and the
            # merge gate refuses a head whose evidence is stale. Rewrite the body.
            number = pr.get("number") if isinstance(pr, dict) else None
            if number:
                try:
                    _github("PATCH", f"/repos/{REPO}/pulls/{number}", {"body": body})
                except Exception as exc:  # noqa: BLE001 - a stale body is not fatal
                    _log(f"could not refresh the PR body: {type(exc).__name__}")
        else:
            _log(f"could not open PR: {exc}")
            return None
    if isinstance(pr, dict) and pr.get("html_url"):
        # The PR was opened with a token whose events GitHub suppresses, so
        # `on: pull_request` never fired and the PR would show no checks. Ask CI
        # to run against the pushed branch; best effort, never fatal.
        if pr.get("head", {}).get("ref"):
            _dispatch_ci(str(pr["head"]["ref"]))
        return pr["html_url"]
    return None


def _pr_health(waiting: list[dict]) -> list:
    """Classify each open agent PR by real CI state.

    Absent the model (older checkout), returns [] and the caller falls back to
    counting PRs, which is the previous behaviour — degraded, never crashing.
    """
    try:
        from genesis_protocol.evolution.ci_health import classify_pr
    except Exception as exc:  # noqa: BLE001
        _log(f"ci_health unavailable: {type(exc).__name__}: {str(exc)[:160]}")
        return []
    try:
        main = _github("GET", f"/repos/{REPO}/git/ref/heads/{BRANCH}")
        main_sha = main.get("object", {}).get("sha") if isinstance(main, dict) else None
    except Exception as exc:  # noqa: BLE001 - a bad read must not stop the cycle
        _log(f"could not read {BRANCH} head: {type(exc).__name__}")
        main_sha = None
    healths = []
    for pr in waiting:
        number = pr.get("number")
        sha = pr.get("head", {}).get("sha", "")
        if not number or not sha:
            continue
        try:
            checks = _github("GET", f"/repos/{REPO}/commits/{sha}/check-runs")
            runs = _github("GET", f"/repos/{REPO}/actions/runs?head_sha={sha}&per_page=100")
            suites = _github("GET", f"/repos/{REPO}/commits/{sha}/check-suites")
        except RuntimeError as exc:
            # Unreadable CI is not green: let the model see nothing and block.
            _log(f"could not read CI for PR #{number}: {exc}")
            checks, runs, suites = {}, {}, {}
        healths.append(
            classify_pr(
                number=int(number),
                branch=str(pr.get("head", {}).get("ref", "")),
                head_sha=sha,
                base_sha=str(pr.get("base", {}).get("sha", "")),
                main_sha=main_sha,
                body=pr.get("body"),
                check_runs=(checks or {}).get("check_runs", []),
                runs=(runs or {}).get("workflow_runs", []),
                suites=(suites or {}).get("check_suites", []),
            )
        )
    return healths


def run_cycle(index: int) -> None:
    try:
        waiting = open_agent_prs()
    except RuntimeError as exc:
        # We could not read the open-PR count. Fail safe: skip this cycle
        # rather than risk opening a PR past the review cap.
        _log(f"could not count open agent PRs; skipping cycle {index}: {exc}")
        return
    healths = _pr_health(waiting)
    if healths:
        from genesis_protocol.evolution.ci_health import notification, plan_capacity
        capacity = plan_capacity(healths)
        if not capacity.may_start:
            _log(f"capacity full: {capacity.blocked_by}; skipping this cycle")
            _notify(f"🧠 Genesis agent paused: {capacity.blocked_by}.")
            return
        for health in healths:
            if health.needs_owner:
                # Truthful per-PR status, not a blanket "N PRs await review".
                _notify(notification(health, repo=REPO))
    elif len(waiting) >= MAX_OPEN_PRS:
        _log(f"{len(waiting)} agent PRs already await review; skipping this cycle")
        _notify(f"🧠 Genesis agent: {len(waiting)} PRs await review, pausing new work.")
        return
    taken = {
        str(p.get("head", {}).get("ref", "")).removeprefix("agent/self-improve-")
        for p in waiting
    }
    # A merged topic is done, not free: proposing it again re-does landed work.
    taken |= merged_topic_slugs()
    topic = choose_topic(index, taken)
    _log(f"cycle {index}: {topic}")
    try:
        start = start_conversation(topic)
    except RuntimeError as exc:
        _log(f"could not start the conversation: {exc}")
        if "NoCredentialsError" in str(exc) or "HTTP 401" in str(exc):
            # The key was valid at startup but is rejected now: it was revoked
            # mid-run. Alert once so the owner is not left guessing.
            _credential_alert(str(exc))
        return
    app_id = poll_until_ready(start)
    if not app_id:
        _log("conversation did not become ready")
        return
    _log(f"conversation {app_id} ready")
    if not wait_until_finished(app_id):
        _log("conversation did not finish cleanly")
        return
    patch = get_patch(app_id)
    if not patch:
        _log("agent produced no patch")
        _notify(f"🧠 Genesis agent cycle '{topic[:50]}': no change produced.")
        return
    verdict = _verify_patch(patch)
    if verdict is not None and not verdict.accepted:
        _log(f"verification rejected the patch: {'; '.join(verdict.reasons)[:600]}")
        _notify(
            f"🛑 Genesis agent cycle '{topic[:50]}': patch verification FAILED, "
            "no PR opened.\n" + "; ".join(verdict.reasons)[:900]
        )
        return
    try:
        pr_url = land_pr(patch, topic, app_id, verification=verdict)
    except Exception as exc:  # noqa: BLE001 - one bad cycle must not kill the loop
        _log(f"land_pr failed: {type(exc).__name__}: {str(exc)[:200]}")
        _notify(f"🧠 Genesis agent cycle '{topic[:50]}': could not land the patch.")
        return
    if pr_url:
        _log(f"opened PR: {pr_url}")
        number = _pr_number(pr_url)
        _notify(
            f"🧠 Genesis ne ek update propose kiya:\n{topic[:80]}\n\n"
            f"{pr_url}\n\n"
            f"Approve + deploy: /approve {number}\n"
            f"Reject: /reject {number}\n"
            f"List: /updates",
            reply_markup=_approve_keyboard(number),
        )
    else:
        _log("could not land the patch as a PR")
        _notify(f"🧠 Genesis agent cycle '{topic[:50]}': patch did not apply; skipped.")


def _pr_number(pr_url: str) -> str:
    return pr_url.rstrip("/").rsplit("/", 1)[-1] if pr_url else "?"


def _approval_available() -> bool:
    """True when the approval package can be imported from here."""
    try:
        from genesis_protocol.updates import handle_command  # noqa: F401

        return True
    except Exception:  # noqa: BLE001
        return False


def main() -> int:
    if "--dry-run" in sys.argv:
        print(TASK.format(repo=REPO, branch=BRANCH, topic=choose_topic(0)))
        return 0
    if "--check-approvals" in sys.argv:
        ok = _approval_available()
        print(f"approval package: {'OK' if ok else 'UNAVAILABLE'}")
        return 0 if ok else 1
    if "--approvals-only" in sys.argv:
        # Land any pending owner decision; needs no OpenHands key.
        process_approvals()
        return 0
    if "--tasks-only" in sys.argv:
        # Run any parked owner order; needs the OpenHands key.
        handled = _safe_process_work_orders()
        _log(f"work orders handled: {handled}")
        return 0
    if not API_KEY:
        _log("OPENHANDS_API_KEY is not set")
        return 1
    ok, reason = check_openhands_credentials()
    if not ok:
        # Fail loudly and stop: running the loop with a rejected key burns hours
        # and produces nothing, which is exactly how the outage went unnoticed.
        _credential_alert(reason)
        return 1
    if "--once" in sys.argv:
        if _safe_process_work_orders() == 0:
            run_cycle(int(time.time() // max(CYCLE_INTERVAL_SECONDS, 1)))
        process_approvals()
        return 0
    if not GITHUB_TOKEN:
        _log("GITHUB_TOKEN is not set; cannot open PRs")
        return 1
    _log(f"starting continuous self-improvement every {CYCLE_INTERVAL_SECONDS}s for {RUN_SECONDS}s")
    _notify(
        "🧠 Genesis 24x7 loop start: main updates propose karta rahunga. "
        "Approve karne ke liye: /updates, phir /approve <number>."
    )
    started = time.monotonic()
    index = int(time.time() // max(CYCLE_INTERVAL_SECONDS, 1))
    # Handle any owner decision that arrived while we were away, before new work.
    _safe_process_approvals()
    _requeue_stuck_orders()
    while time.monotonic() - started < RUN_SECONDS:
        # An explicit owner order takes priority over an autonomous cycle.
        if _safe_process_work_orders() == 0:
            try:
                run_cycle(index)
            except Exception as exc:  # noqa: BLE001 - a bad cycle must not end the run
                _log(f"cycle {index} failed: {type(exc).__name__}: {str(exc)[:200]}")
            index += 1
        # Between cycles, poll for an owner /approve every APPROVAL_TICK_SECONDS
        # so a decision lands in about a minute rather than in 45.
        cycle_due = time.monotonic() + CYCLE_INTERVAL_SECONDS
        while time.monotonic() < min(cycle_due, started + RUN_SECONDS):
            _safe_process_approvals()
            _safe_process_work_orders()
            remaining = min(cycle_due, started + RUN_SECONDS) - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(APPROVAL_TICK_SECONDS, remaining))
    _log("self-improvement loop finished; the next scheduled run takes over")
    return 0


if __name__ == "__main__":
    sys.exit(main())


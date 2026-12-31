#!/usr/bin/env python3
"""Independent verification of the production deployment. Read-only.

    python3 scripts/verify_production.py
    python3 scripts/verify_production.py --json-out /tmp/evidence.json

What it proves, and what it refuses to assume:

* the GitHub ``main`` commit, and whether its check-runs and the deploy workflow
  actually succeeded;
* whether the running Hugging Face Space carries **that** commit - proved from
  the Space's own git history (``deploy: sync from GitHub main (<sha>)``), not
  from a web page that renders whatever the last deploy left behind;
* that the public endpoints answer JSON, without tracebacks and without
  token-shaped strings;
* that the owner-only endpoints refuse an anonymous caller, and that a forged
  mobile bearer token is rejected (the signed-token invariant);
* what the run logs say, if a Hugging Face token is available.

A successful build is not evidence of health, and an empty workflow result is
not evidence of success: a check that could not be read is reported as
``unverified``, never as a pass. Exit code is non-zero when any check fails.
"""
from __future__ import annotations

import argparse
import codecs
import http.client
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

OWNER, REPO = "aakash00a1-byte", "Genesis-protocol-"
SPACE_ID = "GenesisNo/Genesis-Automaton"
SPACE_URL = "https://genesisno-genesis-automaton.hf.space"
GITHUB_API = "https://api.github.com"
HF_API = "https://huggingface.co/api"

#: Endpoints any caller may read, with the gate the code actually declares.
#: ``public`` must answer 200; ``login`` and ``owner`` must refuse anonymously.
ENDPOINTS = (
    ("/api/health", "public"),
    ("/api/identity", "public"),
    ("/api/constitution", "public"),
    ("/api/capabilities", "public"),
    ("/api/research/status", "public"),
    ("/api/research/datasets", "public"),
    ("/api/skills", "login"),
    ("/api/sangh/status", "login"),
    ("/api/sangh/history", "login"),
    ("/api/memory", "login"),
    ("/api/diagnostics", "owner"),
    ("/api/diagnostics/subsystems", "owner"),
    ("/api/agents", "owner"),
    ("/api/guardian/status", "owner"),
    ("/api/recovery/status", "owner"),
    ("/api/evolution/status", "owner"),
    ("/api/mission/status", "owner"),
    ("/api/autonomy/status", "owner"),
    ("/api/coordination/status", "owner"),
    ("/api/admin/stats", "owner"),
    ("/api/telegram/queue", "owner"),
    ("/api/telegram/tasks", "owner"),
)

#: Files compared byte-for-byte between GitHub main and the Space, so "the Space
#: runs main" is checked against content, not just a commit message.
PARITY_FILES = (
    "genesis_protocol/ai/provider_chain.py",
    "genesis_protocol/instagram/publisher.py",
    "web/app.py",
)

SECRET_PATTERNS = (
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"hf_[A-Za-z0-9]{20,}"),
    re.compile(r"sk-[A-Za-z0-9\-_]{20,}"),
    re.compile(r"EAAG[A-Za-z0-9]{20,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"cfat_[A-Za-z0-9_\-]{20,}"),
)
TRACEBACK_MARKERS = ("Traceback (most recent call last)", "Internal Server Error")

PASS, FAIL, UNVERIFIED = "pass", "fail", "unverified"


@dataclass
class Check:
    name: str
    status: str
    detail: str
    evidence: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"name": self.name, "status": self.status,
                "detail": self.detail, "evidence": self.evidence}


def fetch(url: str, *, token: str = "", headers: dict | None = None, timeout: int = 25):
    """Return (status, body_text). Never raises; the status carries the outcome."""
    request = urllib.request.Request(url, headers=dict(headers or {}))
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            return response.status, response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return 0, f"{exc.__class__.__name__}: {exc}"


#: Bytes of a log stream we are willing to consume before calling the read
#: bounded-and-truncated. The Hugging Face ``/logs/run`` endpoint is a live
#: ``text/event-stream`` that never sends EOF while the Space runs, so an
#: unbounded ``read()`` blocks until the socket timeout and proves nothing.
SSE_MAX_BYTES = 256 * 1024
SSE_MAX_SECONDS = 20.0
SSE_READ_TIMEOUT = 8.0

#: A terminal SSE marker means the producer declared the stream finished, so a
#: read that stops here is complete (eligible for PASS) rather than truncated.
_TERMINAL_EVENT = re.compile(
    r"^(?:event:\s*(?:close|end|done|complete|completed|finished)|data:\s*\[DONE\])\s*$",
    re.MULTILINE,
)


@dataclass
class SseRead:
    """Outcome of a bounded Server-Sent Events read.

    ``complete`` is True only when the producer ended the stream (EOF or a
    terminal event). A byte-cap, time-budget or transport failure leaves it
    False: the prefix may be useful evidence but is not proof of health.
    """

    status: int
    body: str
    bytes_read: int
    complete: bool
    reason: str


def read_sse_stream(
    url: str,
    *,
    token: str = "",
    headers: dict | None = None,
    max_bytes: int = SSE_MAX_BYTES,
    max_seconds: float = SSE_MAX_SECONDS,
    read_timeout: float = SSE_READ_TIMEOUT,
) -> SseRead:
    """Consume an SSE stream with a hard byte cap, time budget and per-read timeout.

    Never raises. Stops on a terminal event, EOF, the byte cap, the time budget,
    or a transport error, whichever comes first, so the caller is never blocked
    on a stream that does not end on its own.
    """
    request = urllib.request.Request(url, headers=dict(headers or {}))
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    buffer: list[str] = []
    total = 0
    carry = ""
    status = 0
    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    start = time.monotonic()
    try:
        with urllib.request.urlopen(request, timeout=read_timeout) as response:  # noqa: S310
            status = getattr(response, "status", 200)
            # read1() returns as soon as any bytes are available; read(n) would
            # block until n bytes, which a slow live stream never delivers.
            reader = getattr(response, "read1", None) or response.read
            while True:
                if total >= max_bytes:
                    return SseRead(status, "".join(buffer), total, False, "byte cap reached")
                if time.monotonic() - start >= max_seconds:
                    return SseRead(status, "".join(buffer), total, False, "time budget reached")
                chunk = reader(min(8192, max_bytes - total))
                if not chunk:
                    tail = decoder.decode(b"", final=True)
                    if tail:
                        buffer.append(tail)
                    return SseRead(status, "".join(buffer), total, True, "end of stream")
                piece = decoder.decode(chunk)
                buffer.append(piece)
                total += len(chunk)
                # carry is only for terminal-event detection across a chunk
                # boundary; it must never be re-appended to the body.
                scan = carry + piece
                if _TERMINAL_EVENT.search(scan):
                    return SseRead(status, "".join(buffer), total, True, "terminal event")
                newline = scan.rfind("\n")
                carry = scan[newline + 1:] if newline >= 0 else scan
    except urllib.error.HTTPError as exc:
        return SseRead(exc.code, "".join(buffer), total, False, f"HTTP {exc.code}")
    except (urllib.error.URLError, TimeoutError, OSError,
            http.client.HTTPException) as exc:
        return SseRead(status, "".join(buffer), total, False, exc.__class__.__name__)


def leaks(text: str) -> list[str]:
    """Names of the patterns that matched. Never returns the matched value."""
    return [pattern.pattern for pattern in SECRET_PATTERNS if pattern.search(text)]


def redact(text: str) -> str:
    for pattern in SECRET_PATTERNS:
        text = pattern.sub("<redacted>", text)
    return text


# ------------------------------------------------------------------ GitHub
def check_github(github_token: str) -> tuple[list[Check], str]:
    checks: list[Check] = []
    status, body = fetch(f"{GITHUB_API}/repos/{OWNER}/{REPO}/commits/main", token=github_token)
    if status != 200:
        checks.append(Check("github.main", UNVERIFIED, f"could not read main (HTTP {status})"))
        return checks, ""
    commit = json.loads(body)
    sha = commit["sha"]
    checks.append(Check(
        "github.main", PASS, f"main = {sha[:12]}",
        {"sha": sha, "message": commit["commit"]["message"].splitlines()[0],
         "verified": commit["commit"]["verification"]["verified"],
         "parents": len(commit["parents"])},
    ))

    status, body = fetch(
        f"{GITHUB_API}/repos/{OWNER}/{REPO}/commits/{sha}/check-runs", token=github_token
    )
    if status != 200:
        checks.append(Check("github.checks", UNVERIFIED,
                            f"check-runs unreadable (HTTP {status}); success is NOT assumed"))
    else:
        runs = json.loads(body).get("check_runs", [])
        conclusions = sorted({run.get("conclusion") or run.get("status") for run in runs})
        names = [run["name"] for run in runs]
        ok = bool(runs) and conclusions == ["success"]
        checks.append(Check(
            "github.checks", PASS if ok else FAIL,
            f"{len(runs)} check-run(s): {conclusions}" + ("" if runs else " (none found)"),
            {"names": names, "conclusions": conclusions},
        ))

    status, body = fetch(
        f"{GITHUB_API}/repos/{OWNER}/{REPO}/actions/runs?head_sha={sha}&per_page=30",
        token=github_token,
    )
    if status != 200:
        checks.append(Check("github.workflows", UNVERIFIED, f"runs unreadable (HTTP {status})"))
    else:
        runs = json.loads(body).get("workflow_runs", [])
        wanted = [r for r in runs if r["name"] in {"CI/CD", "Deploy to Hugging Face Space"}]
        bad = [f"{r['name']}:{r.get('conclusion')}" for r in wanted
               if r.get("conclusion") != "success"]
        checks.append(Check(
            "github.workflows", PASS if wanted and not bad else (FAIL if bad else UNVERIFIED),
            f"{len(wanted)} workflow run(s) for this sha; failures={bad or 'none'}",
            {"runs": [{"name": r["name"], "conclusion": r.get("conclusion"),
                       "event": r.get("event")} for r in wanted]},
        ))
    return checks, sha


# ------------------------------------------------------------------- Space
def check_space(hf_token: str, main_sha: str) -> list[Check]:
    checks: list[Check] = []
    status, body = fetch(f"{HF_API}/spaces/{SPACE_ID}")
    if status != 200:
        checks.append(Check("space.metadata", UNVERIFIED, f"HF API HTTP {status}"))
        return checks
    meta = json.loads(body)
    stage = (meta.get("runtime") or {}).get("stage")
    checks.append(Check(
        "space.stage", PASS if stage == "RUNNING" else FAIL, f"runtime stage = {stage}",
        {"stage": stage, "sha": meta.get("sha"), "sdk": meta.get("sdk"),
         "private": meta.get("private")},
    ))

    status, body = fetch(f"{HF_API}/spaces/{SPACE_ID}/commits/main")
    if status != 200:
        checks.append(Check("space.commit", UNVERIFIED, f"commits unreadable (HTTP {status})"))
        return checks
    commits = json.loads(body)
    head = commits[0] if commits else {}
    title = (head.get("title") or "").splitlines()[0] if head else ""
    match = re.search(r"sync from GitHub main \(([0-9a-f]{7,40})\)", title)
    deployed = match.group(1) if match else ""
    agrees = bool(deployed) and main_sha.startswith(deployed)
    checks.append(Check(
        "space.commit",
        PASS if agrees else (UNVERIFIED if not deployed else FAIL),
        (f"Space HEAD {head.get('id', '')[:10]} carries GitHub main {deployed}"
         if agrees else
         f"Space HEAD '{title[:80]}' does not name GitHub main {main_sha[:12]}"),
        {"space_head": head.get("id"), "title": title, "deployed_github_sha": deployed,
         "github_main": main_sha, "recent": [c.get("title", "")[:60] for c in commits[:5]]},
    ))
    return checks


# -------------------------------------------------------------- endpoints
def check_endpoints() -> list[Check]:
    checks: list[Check] = []
    for path, gate in ENDPOINTS:
        status, body = fetch(SPACE_URL + path)
        try:
            payload = json.loads(body)
            parsed = True
        except json.JSONDecodeError:
            payload, parsed = None, False
        problems = []
        if gate == "public":
            if status != 200:
                problems.append(f"HTTP {status}, expected 200")
            if not parsed:
                problems.append("not JSON")
            if any(marker in body for marker in TRACEBACK_MARKERS):
                problems.append("traceback")
        else:
            if status == 200:
                problems.append("OPEN: an anonymous caller received 200")
            elif status not in (401, 403):
                problems.append(f"HTTP {status}, expected 401/403")
            if parsed and isinstance(payload, dict) and "error" not in payload:
                problems.append("refusal carried no error field")
        found = leaks(body)
        if found:
            problems.append(f"secret-shaped string ({len(found)} pattern(s))")
        checks.append(Check(
            f"endpoint{path}", PASS if not problems else FAIL,
            f"{gate} gate ok (HTTP {status})" if not problems else "; ".join(problems),
            {"status": status, "gate": gate, "json": parsed,
             "keys": sorted(payload)[:12] if isinstance(payload, dict) else None},
        ))
    return checks


def check_payload_substance() -> list[Check]:
    """A 200 is not enough: the body must say something true and specific."""
    checks: list[Check] = []

    status, body = fetch(SPACE_URL + "/api/health")
    try:
        health = json.loads(body)
    except json.JSONDecodeError:
        health = {}
    ok = (status == 200 and health.get("status") == "healthy"
          and health.get("entrypoint") == "web/app.py")
    checks.append(Check(
        "content.health", PASS if ok else FAIL,
        (f"healthy, entrypoint {health.get('entrypoint')}, "
         f"limiter {health.get('rate_limiter')}" if ok else
         f"health body does not describe this app: {health}"),
        health,
    ))

    status, body = fetch(SPACE_URL + "/api/identity")
    try:
        identity = json.loads(body)
    except json.JSONDecodeError:
        identity = {}
    providers = identity.get("providers") or []
    available = [p.get("name") for p in providers if p.get("available")]
    ok = (status == 200 and identity.get("entity") == "GLUTEN"
          and identity.get("default_provider") and isinstance(providers, list)
          and isinstance(identity.get("owner_configured"), bool))
    checks.append(Check(
        "content.identity", PASS if ok else FAIL,
        (f"entity GLUTEN, default provider {identity.get('default_provider')}/"
         f"{identity.get('default_model')}, {len(available)} provider(s) available, "
         f"owner_configured={identity.get('owner_configured')}" if ok else
         "identity body is missing entity/provider/owner_configured"),
        {"entity": identity.get("entity"),
         "default_provider": identity.get("default_provider"),
         "default_model": identity.get("default_model"),
         "available_providers": available,
         "owner_configured": identity.get("owner_configured")},
    ))

    status, body = fetch(SPACE_URL + "/api/capabilities")
    try:
        caps = json.loads(body)
    except json.JSONDecodeError:
        caps = {}
    # The work loop ships on by design (GLUTEN_WORK_LOOP), so requiring False
    # here failed on every healthy run. The fact worth checking is that the
    # body states the flag AND that it agrees with the runner block published
    # beside it - "True" beside a dead thread, or no field at all, is the lie.
    autonomy = caps.get("background_autonomy")
    running = (caps.get("background") or {}).get("running")
    ok = (status == 200 and isinstance(autonomy, bool)
          and isinstance(running, bool) and autonomy is running)
    checks.append(Check(
        "content.capabilities", PASS if ok else FAIL,
        (f"background_autonomy={str(autonomy).lower()} matches the runner thread"
         if ok else
         "capabilities body does not state background_autonomy consistently"),
        {"background_autonomy": autonomy, "background_running": running,
         "providers_available": caps.get("providers_available")},
    ))

    # The science rests on pinned data: a hash mismatch means the deployed copy
    # is not the copy the studies were run against, and every report from it is
    # unverifiable. Checked on the live Space, not just in the repo.
    status, body = fetch(SPACE_URL + "/api/research/datasets")
    try:
        datasets = json.loads(body)
    except json.JSONDecodeError:
        datasets = {}
    entries = datasets.get("datasets") or {}
    broken = [name for name, entry in entries.items() if not entry.get("ok")]
    studies = datasets.get("studies") or []
    ok = (status == 200 and datasets.get("ok") is True and bool(entries)
          and not broken and bool(studies))
    checks.append(Check(
        "content.datasets", PASS if ok else FAIL,
        (f"{len(entries)} pinned dataset(s) match their hashes; "
         f"{len(studies)} real-data study/studies available" if ok else
         f"dataset integrity not confirmed (HTTP {status}, "
         f"ok={datasets.get('ok')}, broken={broken}, studies={len(studies)})"),
        {"datasets": {name: entry.get("ok") for name, entry in entries.items()},
         "studies": studies},
    ))
    return checks


def check_file_parity(main_sha: str, github_token: str) -> list[Check]:
    """Compare deployed bytes with GitHub main, file by file."""
    import hashlib

    checks: list[Check] = []
    for path in PARITY_FILES:
        gh_status, gh_body = fetch(
            f"https://raw.githubusercontent.com/{OWNER}/{REPO}/{main_sha}/{path}"
        )
        hf_status, hf_body = fetch(
            f"https://huggingface.co/spaces/{SPACE_ID}/resolve/main/{path}"
        )
        if gh_status != 200 or hf_status != 200:
            checks.append(Check(
                f"parity{path}", UNVERIFIED,
                f"could not fetch both copies (github HTTP {gh_status}, space HTTP {hf_status})",
            ))
            continue
        gh_hash = hashlib.sha256(gh_body.encode()).hexdigest()
        hf_hash = hashlib.sha256(hf_body.encode()).hexdigest()
        checks.append(Check(
            f"parity{path}",
            PASS if gh_hash == hf_hash else FAIL,
            ("identical bytes" if gh_hash == hf_hash else
             f"differs: github {gh_hash[:12]} vs space {hf_hash[:12]}"),
            {"github_sha256": gh_hash, "space_sha256": hf_hash},
        ))
    return checks


def check_forged_bearer() -> list[Check]:
    """The signed-token invariant: an unsigned mobile bearer must be rejected."""
    status, _ = fetch(
        SPACE_URL + "/api/memory",
        headers={"Authorization": "Bearer genesis_mobile_1_0"},
    )
    return [Check(
        "gate.forged_bearer",
        FAIL if status == 200 else PASS,
        ("ACCEPTED a forged mobile token" if status == 200
         else f"forged mobile token rejected (HTTP {status})"),
        {"status": status},
    )]


def check_logs(hf_token: str) -> list[Check]:
    if not hf_token:
        return [Check("space.logs", UNVERIFIED, "no Hugging Face token; logs not read")]
    read = read_sse_stream(f"{HF_API}/spaces/{SPACE_ID}/logs/run", token=hf_token)
    if read.status != 200:
        return [Check("space.logs", UNVERIFIED,
                      f"log endpoint HTTP {read.status} ({read.reason})")]
    tracebacks = read.body.count("Traceback (most recent call last)")
    errors = len(re.findall(r"\bERROR\b", read.body))
    found = leaks(read.body)
    lines = read.body.splitlines()
    detail = (f"{len(lines)} log line(s) in {read.bytes_read} byte(s), "
              f"{tracebacks} traceback(s), {errors} ERROR line(s)")
    if found:
        detail += f", {len(found)} secret-shaped pattern(s)"
    if found or tracebacks:
        status = FAIL
        detail += " - real failure signals found in the read prefix"
    elif not read.complete:
        status = UNVERIFIED
        detail += (f" - read truncated ({read.reason}); no failure signals in the "
                   "prefix, which is not proof of health")
    elif read.bytes_read == 0:
        status = UNVERIFIED
        detail += " - stream ended with no data; nothing to certify"
    elif errors:
        status = UNVERIFIED
        detail += " - ERROR line(s) present in a complete read; not certified healthy"
    else:
        status = PASS
    return [Check(
        "space.logs",
        status,
        detail,
        {"tracebacks": tracebacks, "errors": errors, "secret_patterns": len(found),
         "bytes_read": read.bytes_read, "complete": read.complete,
         "reason": read.reason,
         "tail": [redact(line) for line in lines[-5:]]},
    )]


# -------------------------------------------------------------------- main
def run(hf_token: str, github_token: str) -> dict:
    checks, main_sha = check_github(github_token)
    checks += check_space(hf_token, main_sha)
    checks += check_file_parity(main_sha, github_token)
    checks += check_endpoints()
    checks += check_payload_substance()
    checks += check_forged_bearer()
    checks += check_logs(hf_token)
    failed = [c for c in checks if c.status == FAIL]
    unverified = [c for c in checks if c.status == UNVERIFIED]
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "targets": {"github": f"{OWNER}/{REPO}", "space": SPACE_ID, "url": SPACE_URL},
        "summary": {
            "checks": len(checks),
            "passed": sum(1 for c in checks if c.status == PASS),
            "failed": len(failed),
            "unverified": len(unverified),
            "failed_names": [c.name for c in failed],
            "unverified_names": [c.name for c in unverified],
        },
        "checks": [c.to_dict() for c in checks],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json-out", default="", help="write the full evidence to this path")
    parser.add_argument("--hf-token-env", default="Huggingface",
                        help="env var holding the Hugging Face token (never printed)")
    parser.add_argument("--github-token-env", default="GITHUB_TOKEN")
    args = parser.parse_args(argv)

    hf_token = os.environ.get(args.hf_token_env, "") or os.environ.get("HF_TOKEN", "")
    github_token = os.environ.get(args.github_token_env, "")

    report = run(hf_token, github_token)
    summary = report["summary"]
    print(f"GitHub : {report['targets']['github']}")
    print(f"Space  : {report['targets']['space']} ({report['targets']['url']})")
    print(f"checks : {summary['checks']} total, {summary['passed']} pass, "
          f"{summary['failed']} fail, {summary['unverified']} unverified")
    for check in report["checks"]:
        print(f"  [{check['status']:10}] {check['name']:42} {check['detail']}")
    if summary["unverified_names"]:
        print("NOT VERIFIED (no evidence either way): "
              + ", ".join(summary["unverified_names"]))
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"evidence written to {args.json_out}")
    return 0 if summary["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

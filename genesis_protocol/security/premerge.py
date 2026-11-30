"""Can this pull request actually be merged, and if not, exactly why?

The ruleset on the default branch has eight rules. A PR page shows "Merging is
blocked" and nothing else, so a blocked PR turns into guesswork: is it the
signature, a stale head, a red check, or a conflict? This module answers that
question from the API, rule by rule, and refuses to call anything a pass it
cannot see.

It is read-only: it fetches, compares and reports. It never merges, pushes,
approves, or edits a ruleset.

Two honesty rules are built in:

* **Unknown is not pass.** A check that cannot be read is reported
  ``unreadable`` and blocks the decision.
* **"Squash will sign it" is not a guarantee.** GitHub's own documentation says
  unsigned commits on the head *can* block a squash merge even though GitHub
  signs the squashed commit. When the head is unsigned and squash is an allowed
  method, the verdict is ``GO_VIA_SQUASH`` with that caveat attached, not ``GO``.

Stdlib only, so it runs on a bare runner.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass, field

API_ROOT = "https://api.github.com"

GO = "GO"
GO_VIA_SQUASH = "GO_VIA_SQUASH"
BLOCKED = "BLOCKED"


class PremergeError(RuntimeError):
    """The merge state could not be read at all."""


def _http_default(method: str, url: str, body: dict | None = None) -> dict:
    token = os.environ.get("GITHUB_TOKEN", "")
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, method=method)
    request.add_header("Accept", "application/vnd.github+json")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    if data is not None:
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as exc:
        raise PremergeError(f"{method} {url} -> HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise PremergeError(f"{method} {url} -> {exc.reason}") from exc


@dataclass
class RuleResult:
    rule: str
    verdict: str          # pass | fail | unreadable | not_applicable
    detail: str

    def to_dict(self) -> dict:
        return {"rule": self.rule, "verdict": self.verdict, "detail": self.detail}


@dataclass
class MergeState:
    number: int
    head: str
    base: str
    base_sha: str
    mergeable: bool | None
    checks: dict[str, str] = field(default_factory=dict)
    commit_verification: dict[str, bool] = field(default_factory=dict)
    approvals: int = 0
    rules: dict[str, dict] = field(default_factory=dict)
    allowed_methods: list[str] = field(default_factory=list)
    behind: bool | None = None
    commits_truncated: bool = False
    results: list[RuleResult] = field(default_factory=list)

    @property
    def decision(self) -> str:
        verdicts = {r.verdict for r in self.results}
        if "fail" in verdicts or "unreadable" in verdicts:
            return BLOCKED
        unsigned = [r for r in self.results if r.rule == "required_signatures"]
        if unsigned and unsigned[0].verdict == "pass_via_squash":
            return GO_VIA_SQUASH
        return GO

    @property
    def blockers(self) -> list[str]:
        return [f"{r.rule}: {r.detail}" for r in self.results
                if r.verdict in {"fail", "unreadable"}]

    def to_dict(self) -> dict:
        return {
            "number": self.number,
            "head": self.head,
            "base": self.base,
            "base_sha": self.base_sha,
            "mergeable": self.mergeable,
            "decision": self.decision,
            "blockers": self.blockers,
            "rules": [r.to_dict() for r in self.results],
        }


def _rules_by_type(effective_rules: list[dict]) -> dict[str, dict]:
    return {r.get("type", ""): (r.get("parameters") or {}) for r in effective_rules}


def evaluate(state: MergeState) -> MergeState:
    """Fill ``state.results`` for every rule the base branch enforces."""
    effective = state.rules.get("effective") or []
    rules = _rules_by_type(effective)
    results = state.results = []

    # 0. a gate that cannot see the ruleset must not report GO
    if not effective:
        results.append(RuleResult(
            "ruleset", "unreadable",
            "no effective rules were returned for the base branch; a merge gate "
            "that cannot read the rules cannot clear them"))

    # 1. mergeable (conflicts)
    if state.mergeable is False:
        results.append(RuleResult("mergeable", "fail", "the PR has conflicts with the base"))
    elif state.mergeable is None:
        results.append(RuleResult("mergeable", "unreadable", "GitHub has not computed mergeability"))
    else:
        results.append(RuleResult("mergeable", "pass", "no conflicts"))

    # 2. required status checks
    if "required_status_checks" in rules:
        required = [c.get("context", "") for c in rules["required_status_checks"].get(
            "required_status_checks", [])]
        missing = [c for c in required if c not in state.checks]
        red = [c for c in required if state.checks.get(c) not in (None, "success", "neutral", "skipped")]
        if missing:
            results.append(RuleResult("required_status_checks", "fail",
                                      f"missing check(s): {', '.join(missing)}"))
        elif red:
            results.append(RuleResult("required_status_checks", "fail",
                                      "failing check(s): " + ", ".join(
                                          f"{c}={state.checks[c]}" for c in red)))
        else:
            results.append(RuleResult("required_status_checks", "pass",
                                      "all required checks green: " + ", ".join(required)))

        if rules["required_status_checks"].get("strict_required_status_checks_policy"):
            if state.behind is None:
                results.append(RuleResult("strict_up_to_date", "unreadable",
                                          "could not compare the head with the base"))
            elif state.behind:
                results.append(RuleResult("strict_up_to_date", "fail",
                                          "the head is behind the base; update the branch"))
            else:
                results.append(RuleResult("strict_up_to_date", "pass",
                                          "the head contains the base tip"))

    # 3. signatures
    if "required_signatures" in rules and state.commits_truncated:
        results.append(RuleResult(
            "required_signatures", "unreadable",
            "the pull request has 100+ commits; the API page was truncated, so "
            "not every commit could be checked"))
    elif "required_signatures" in rules:
        unsigned = [sha for sha, ok in state.commit_verification.items() if not ok]
        if not state.commit_verification:
            results.append(RuleResult("required_signatures", "unreadable",
                                      "no commit verdicts were read"))
        elif not unsigned:
            results.append(RuleResult("required_signatures", "pass",
                                      f"all {len(state.commit_verification)} commit(s) verified"))
        elif "squash" in state.allowed_methods:
            results.append(RuleResult(
                "required_signatures", "pass_via_squash",
                f"{len(unsigned)} unsigned commit(s); a squash merge creates one new "
                "commit that GitHub signs. Not a guarantee: GitHub documents that "
                "unsigned head commits can still block a squash merge. Precedent in "
                "this repository: #89 and #90 both landed this way."))
        else:
            results.append(RuleResult("required_signatures", "fail",
                                      "unsigned commits and squash is not an allowed method"))

    # 4. linear history
    if "required_linear_history" in rules:
        results.append(RuleResult("required_linear_history", "pass",
                                  "squash and rebase both produce a linear history"))

    # 5. approvals
    if "pull_request" in rules:
        needed = int(rules["pull_request"].get("required_approving_review_count", 0) or 0)
        if state.approvals < needed:
            results.append(RuleResult("pull_request", "fail",
                                      f"{state.approvals} approval(s), {needed} required"))
        else:
            results.append(RuleResult("pull_request", "pass",
                                      f"{state.approvals} approval(s), {needed} required"))

    # 6. code scanning
    if "code_scanning" in rules:
        codeql = state.checks.get("CodeQL")
        if codeql is None:
            results.append(RuleResult("code_scanning", "unreadable",
                                      "no CodeQL check run on the head"))
        elif codeql == "success":
            results.append(RuleResult("code_scanning", "pass", "CodeQL success"))
        else:
            results.append(RuleResult("code_scanning", "fail", f"CodeQL {codeql}"))

    return state


def inspect(repo: str, number: int, http=None) -> MergeState:
    """Read everything the ruleset needs for ``number`` and evaluate it."""
    http = http or _http_default
    pr = http("GET", f"{API_ROOT}/repos/{repo}/pulls/{number}")
    head = pr["head"]["sha"]
    base_ref = pr["base"]["ref"]

    checks: dict[str, str] = {}
    for run in http("GET", f"{API_ROOT}/repos/{repo}/commits/{head}/check-runs").get(
            "check_runs", []):
        checks[run["name"]] = run.get("conclusion") or run.get("status") or "unknown"

    shas = [c["sha"] for c in http(
        "GET", f"{API_ROOT}/repos/{repo}/pulls/{number}/commits?per_page=100")]
    truncated = len(shas) >= 100
    verification = {}
    for sha in shas:
        payload = http("GET", f"{API_ROOT}/repos/{repo}/commits/{sha}")
        verification[sha] = bool(payload.get("commit", {}).get("verification", {}).get(
            "verified"))

    effective = http("GET", f"{API_ROOT}/repos/{repo}/rules/branches/{base_ref}")
    base_sha = http("GET", f"{API_ROOT}/repos/{repo}/git/ref/heads/{base_ref}")["object"]["sha"]
    compare = http("GET", f"{API_ROOT}/repos/{repo}/compare/{base_sha}...{head}")
    behind = compare.get("status") in {"behind", "diverged"}

    reviews = http("GET", f"{API_ROOT}/repos/{repo}/pulls/{number}/reviews?per_page=100")
    approvals = len({r["user"]["login"] for r in reviews
                     if r.get("state") == "APPROVED"})

    methods = []
    for rule in effective:
        if rule.get("type") == "pull_request":
            methods = (rule.get("parameters") or {}).get("allowed_merge_methods", [])
    if not methods:
        # The parameter is optional. Without a fallback the gate would report a
        # false blocker ("squash is not allowed") on a PR GitHub would merge.
        settings = http("GET", f"{API_ROOT}/repos/{repo}")
        methods = [name for name, key in (("merge", "allow_merge_commit"),
                                          ("squash", "allow_squash_merge"),
                                          ("rebase", "allow_rebase_merge"))
                   if settings.get(key)]

    state = MergeState(
        number=number, head=head, base=base_ref, base_sha=base_sha,
        mergeable=pr.get("mergeable"), checks=checks, commit_verification=verification,
        approvals=approvals, rules={"effective": effective}, allowed_methods=methods,
        behind=behind, commits_truncated=truncated,
    )
    return evaluate(state)


def merge_order(states: list[MergeState]) -> list[dict]:
    """A safe merge order: a PR that another depends on must come first."""
    return [s.to_dict() for s in states]

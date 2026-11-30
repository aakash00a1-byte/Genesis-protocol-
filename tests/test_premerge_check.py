"""The merge gate must say "blocked" for the right reason, and never guess.

Every case here is a state a real PR has been in: unsigned head, red check,
stale head, missing check, unreadable API. The gate is only useful if it names
the blocker instead of repeating "Merging is blocked".
"""

import copy

from genesis_protocol.security.premerge import (
    BLOCKED,
    GO,
    GO_VIA_SQUASH,
    MergeState,
    evaluate,
    inspect,
)

SIGNED = "a" * 40
UNSIGNED = "b" * 40

EFFECTIVE = [
    {"type": "required_status_checks", "parameters": {
        "strict_required_status_checks_policy": True,
        "required_status_checks": [{"context": "lint"}, {"context": "test"}]}},
    {"type": "required_signatures", "parameters": {}},
    {"type": "required_linear_history", "parameters": {}},
    {"type": "pull_request", "parameters": {
        "required_approving_review_count": 0,
        "allowed_merge_methods": ["merge", "squash", "rebase"]}},
    {"type": "code_scanning", "parameters": {}},
]


def state(**overrides) -> MergeState:
    base = {
        "number": 1, "head": UNSIGNED, "base": "main", "base_sha": "c" * 40,
        "mergeable": True,
        "checks": {"lint": "success", "test": "success", "CodeQL": "success"},
        "commit_verification": {UNSIGNED: False},
        "approvals": 0, "rules": {"effective": EFFECTIVE},
        "allowed_methods": ["merge", "squash", "rebase"], "behind": False,
    }
    base.update(overrides)
    return MergeState(**base)


def verdict(merge_state, rule):
    return next(r.verdict for r in merge_state.results if r.rule == rule)


def test_a_signed_pr_is_plain_go():
    result = evaluate(state(head=SIGNED, commit_verification={SIGNED: True}))
    assert result.decision == GO
    assert verdict(result, "required_signatures") == "pass"


def test_an_unsigned_pr_is_go_via_squash_and_says_so():
    result = evaluate(state())
    assert result.decision == GO_VIA_SQUASH
    detail = next(r.detail for r in result.results if r.rule == "required_signatures")
    assert "not a guarantee" in detail.lower()


def test_unsigned_without_squash_is_blocked():
    result = evaluate(state(allowed_methods=["merge"]))
    assert result.decision == BLOCKED
    assert "squash is not an allowed method" in " ".join(result.blockers)


def test_a_red_check_blocks_and_names_it():
    result = evaluate(state(head=SIGNED, commit_verification={SIGNED: True},
                            checks={"lint": "success", "test": "failure", "CodeQL": "success"}))
    assert result.decision == BLOCKED
    assert "test=failure" in " ".join(result.blockers)


def test_a_missing_required_check_blocks():
    result = evaluate(state(head=SIGNED, commit_verification={SIGNED: True},
                            checks={"lint": "success", "CodeQL": "success"}))
    assert result.decision == BLOCKED
    assert "missing check(s): test" in " ".join(result.blockers)


def test_a_stale_head_blocks_under_strict_policy():
    result = evaluate(state(head=SIGNED, commit_verification={SIGNED: True}, behind=True))
    assert result.decision == BLOCKED
    assert verdict(result, "strict_up_to_date") == "fail"


def test_conflicts_block():
    result = evaluate(state(mergeable=False))
    assert result.decision == BLOCKED
    assert verdict(result, "mergeable") == "fail"


def test_unreadable_mergeability_blocks_rather_than_passes():
    result = evaluate(state(mergeable=None))
    assert result.decision == BLOCKED
    assert verdict(result, "mergeable") == "unreadable"


def test_missing_codeql_is_unreadable_not_pass():
    result = evaluate(state(head=SIGNED, commit_verification={SIGNED: True},
                            checks={"lint": "success", "test": "success"}))
    assert result.decision == BLOCKED
    assert verdict(result, "code_scanning") == "unreadable"


def test_no_commit_verdicts_is_unreadable():
    result = evaluate(state(commit_verification={}))
    assert result.decision == BLOCKED
    assert verdict(result, "required_signatures") == "unreadable"


def test_approvals_are_counted_against_the_rule():
    effective = copy.deepcopy([r for r in EFFECTIVE if r["type"] == "pull_request"])
    effective[0]["parameters"] = {"required_approving_review_count": 2,
                                  "allowed_merge_methods": ["squash"]}
    result = evaluate(state(head=SIGNED, commit_verification={SIGNED: True},
                            rules={"effective": effective}, approvals=1))
    assert result.decision == BLOCKED
    assert "1 approval(s), 2 required" in " ".join(result.blockers)


# --- inspect() wiring, against a fake API ----------------------------------

def fake_api(pr_overrides=None, effective=None, check_runs=None, verified=True,
             repo_settings=None):
    calls = []

    def http(method, url, body=None):
        calls.append(url)
        if "/pulls/7/reviews" in url:
            return []
        if "/pulls/7/commits" in url:
            return [{"sha": SIGNED}]
        if "/pulls/7" in url:
            payload = {"number": 7, "head": {"sha": SIGNED}, "base": {"ref": "main", "sha": "c" * 40},
                       "mergeable": True}
            payload.update(pr_overrides or {})
            return payload
        if "/commits/" in url and "check-runs" in url:
            return {"check_runs": check_runs if check_runs is not None else [
                {"name": "lint", "conclusion": "success"},
                {"name": "test", "conclusion": "success"},
                {"name": "CodeQL", "conclusion": "success"}]}
        if "/commits/" in url:
            return {"commit": {"verification": {"verified": verified}}}
        if "/rules/branches/" in url:
            return effective if effective is not None else EFFECTIVE
        if "/git/ref/heads/" in url:
            return {"object": {"sha": "c" * 40}}
        if "/compare/" in url:
            return {"status": "ahead"}
        if url.endswith("/repos/o/r"):
            return repo_settings if repo_settings is not None else {
                "allow_squash_merge": True, "allow_merge_commit": False,
                "allow_rebase_merge": False}
        raise AssertionError(f"unexpected url {url}")

    http.calls = calls
    return http


def test_inspect_reads_every_rule_from_the_api():
    result = inspect("o/r", 7, fake_api())
    assert result.number == 7
    assert {r.rule for r in result.results} >= {
        "mergeable", "required_status_checks", "strict_up_to_date",
        "required_signatures", "required_linear_history", "pull_request", "code_scanning"}


def test_inspect_reports_blocked_for_a_red_checksuite():
    result = inspect("o/r", 7, fake_api(check_runs=[{"name": "lint", "conclusion": "failure"}]))
    assert result.decision == BLOCKED


def test_inspect_reports_go_via_squash_for_an_unsigned_head():
    result = inspect("o/r", 7, fake_api(verified=False))
    assert result.decision == GO_VIA_SQUASH


def test_inspect_is_read_only():
    http = fake_api()
    inspect("o/r", 7, http)
    assert all(url.startswith("https://api.github.com/") for url in http.calls)
    assert not any(m in url for url in http.calls for m in ("/merge", "/reviews/", "PATCH"))


# --- fail-closed cases found by the V7 audit ------------------------------

def test_an_empty_ruleset_is_unreadable_not_go():
    """A gate that cannot see the ruleset must not clear the PR."""
    result = evaluate(state(head=SIGNED, commit_verification={SIGNED: True},
                            rules={"effective": []}))
    assert result.decision == BLOCKED
    assert verdict(result, "ruleset") == "unreadable"


def test_a_truncated_commit_list_is_unreadable():
    result = evaluate(state(commits_truncated=True))
    assert result.decision == BLOCKED
    assert verdict(result, "required_signatures") == "unreadable"
    assert "truncated" in " ".join(result.blockers)


def test_inspect_refuses_an_unreadable_ruleset():
    result = inspect("o/r", 7, fake_api(effective=[]))
    assert result.decision == BLOCKED
    assert verdict(result, "ruleset") == "unreadable"



#: The same ruleset without ``allowed_merge_methods``: the parameter is optional.
EFFECTIVE_WITHOUT_METHODS = [
    {k: v for k, v in rule.items() if k != "parameters"} | {"parameters": {}}
    if rule["type"] == "pull_request" else rule
    for rule in EFFECTIVE
]


def test_merge_methods_fall_back_to_the_repository_settings():
    """Without the fallback the gate reported a false blocker on a mergeable PR."""
    result = inspect("o/r", 7, fake_api(effective=EFFECTIVE_WITHOUT_METHODS,
                                        verified=False))
    assert verdict(result, "required_signatures") == "pass_via_squash"
    assert result.decision == GO_VIA_SQUASH


def test_no_merge_method_at_all_still_blocks():
    api = fake_api(effective=EFFECTIVE_WITHOUT_METHODS, verified=False,
                   repo_settings={"allow_merge_commit": False,
                                  "allow_squash_merge": False,
                                  "allow_rebase_merge": False})
    assert inspect("o/r", 7, api).decision == BLOCKED

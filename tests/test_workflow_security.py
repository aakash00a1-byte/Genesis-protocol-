"""The signing workflows are a supply-chain surface, so their shape is asserted.

A workflow that holds a private key can be turned against its owner in three
ways, and each one is checked here rather than trusted:

1. a trigger that fires without a human (push, pull_request_target, workflow_run);
2. an over-broad ``permissions`` block;
3. untrusted input interpolated straight into a ``run:`` script.

The key itself is never read by these tests - only the YAML shape.
"""

from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"


def load(name: str) -> dict:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def jobs_of(doc: dict) -> dict:
    return doc.get("jobs") or {}


def steps_of(doc: dict) -> list[dict]:
    return [step for job in jobs_of(doc).values() for step in (job.get("steps") or [])]


def run_scripts(doc: dict) -> list[str]:
    return [step["run"] for step in steps_of(doc) if "run" in step]


@pytest.mark.parametrize("name", ["sign-branch.yml", "verify-signatures.yml"])
def test_no_trigger_that_runs_without_a_human(name):
    doc = load(name)
    # YAML parses the bare key `on` as the boolean True
    triggers = doc.get("on", doc.get(True))
    assert isinstance(triggers, (dict, str, list))
    if isinstance(triggers, dict):
        assert "pull_request_target" not in triggers
        assert "workflow_run" not in triggers
        assert "push" not in triggers


def test_the_signing_workflow_is_manual_only_and_keyed_to_the_environment():
    doc = load("sign-branch.yml")
    triggers = doc.get("on", doc.get(True))
    assert list(triggers) == ["workflow_dispatch"]
    job = next(iter(jobs_of(doc).values()))
    assert job.get("environment") == "signing", "the key must sit behind an approval gate"


def test_signing_permissions_are_the_two_it_needs_and_no_more():
    doc = load("sign-branch.yml")
    assert doc["permissions"] == {"contents": "write", "actions": "write"}


def test_the_verifier_is_read_only():
    doc = load("verify-signatures.yml")
    assert doc["permissions"] == {"contents": "read"}
    assert "SSH_SIGNING_KEY" not in (WORKFLOWS / "verify-signatures.yml").read_text(encoding="utf-8")


def test_the_signing_workflow_refuses_the_default_branch():
    scripts = "\n".join(run_scripts(load("sign-branch.yml")))
    assert "refusing to sign the default branch" in scripts
    assert "main|master" in scripts


def test_the_key_is_removed_even_when_a_step_fails():
    doc = load("sign-branch.yml")
    removal = [s for s in steps_of(doc) if "rm -f" in (s.get("run") or "")]
    assert removal, "no key-removal step"
    assert all(step.get("if") == "always()" for step in removal)


def test_no_untrusted_expression_is_interpolated_into_a_script():
    """`${{ github.event.* }}` inside `run:` is script injection."""
    for name in ("sign-branch.yml", "verify-signatures.yml"):
        for script in run_scripts(load(name)):
            for needle in ("${{ github.event", "${{ inputs.", "${{ github.head_ref",
                           "${{ github.ref_name"):
                assert needle not in script, f"{name}: interpolates {needle} into a run block"


def test_the_workflow_definition_must_be_the_default_branch_copy():
    scripts = "\n".join(run_scripts(load("sign-branch.yml")))
    assert "github.workflow_ref" in scripts or "WORKFLOW_REF" in scripts


def test_a_wrong_key_is_refused_before_the_push():
    doc = load("sign-branch.yml")
    steps = steps_of(doc)
    names = [s.get("name", "") for s in steps]
    guard = next(i for i, n in enumerate(names) if "not the owner's registered signing key" in n)
    push = next(i for i, n in enumerate(names) if n == "Sign the branch")
    assert guard < push, "the fingerprint check must run before anything is signed or pushed"

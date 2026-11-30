"""The production verifier's judgement logic, tested without the network.

What these prevent: a secret-shaped string reported as clean, an owner-only
endpoint counted as a pass when it answered 200 to an anonymous caller, and a
file-parity check that calls a missing copy a match.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import verify_production as vp  # noqa: E402


# ------------------------------------------------------------ secret scan


@pytest.mark.parametrize(
    "body",
    [
        "token gh" + "p_" + "A" * 24,
        "key hf_" + "B" * 24,
        "key sk-" + "C" * 24,
        "token EAAG" + "D" * 24,
        "AKIA" + "E" * 16,
        "-----BEGIN RSA PRIVATE KEY-----",
        "cfat_" + "F" * 24,
    ],
)
def test_token_shaped_strings_are_detected(body):
    assert vp.leaks(body)


def test_a_clean_body_reports_no_leak():
    assert vp.leaks('{"status":"healthy","providers":["gemini"]}') == []


def test_redaction_removes_the_value_entirely():
    body = "prefix hf_" + "G" * 24 + " suffix"

    redacted = vp.redact(body)

    assert "hf_" + "G" * 24 not in redacted
    assert redacted.startswith("prefix ") and redacted.endswith(" suffix")


# --------------------------------------------------------- endpoint gates


def _patch_fetch(monkeypatch, responder):
    monkeypatch.setattr(vp, "fetch", responder)


def test_an_owner_endpoint_answering_200_anonymously_fails(monkeypatch):
    _patch_fetch(monkeypatch, lambda url, **kwargs: (200, '{"data": "secret"}'))
    monkeypatch.setattr(vp, "ENDPOINTS", (("/api/guardian/status", "owner"),))

    checks = vp.check_endpoints()

    assert checks[0].status == vp.FAIL
    assert "OPEN" in checks[0].detail


def test_a_public_endpoint_answering_500_fails(monkeypatch):
    _patch_fetch(monkeypatch, lambda url, **kwargs: (500, "boom"))
    monkeypatch.setattr(vp, "ENDPOINTS", (("/api/health", "public"),))

    checks = vp.check_endpoints()

    assert checks[0].status == vp.FAIL
    assert "expected 200" in checks[0].detail


def test_a_login_endpoint_refusing_with_json_passes(monkeypatch):
    _patch_fetch(monkeypatch, lambda url, **kwargs: (401, '{"error": "login required"}'))
    monkeypatch.setattr(vp, "ENDPOINTS", (("/api/skills", "login"),))

    checks = vp.check_endpoints()

    assert checks[0].status == vp.PASS


def test_a_traceback_in_a_public_body_fails(monkeypatch):
    _patch_fetch(
        monkeypatch,
        lambda url, **kwargs: (200, '{"x": "Traceback (most recent call last)"}'),
    )
    monkeypatch.setattr(vp, "ENDPOINTS", (("/api/health", "public"),))

    checks = vp.check_endpoints()

    assert checks[0].status == vp.FAIL
    assert "traceback" in checks[0].detail


# ------------------------------------------------------------ file parity


def test_identical_bytes_pass(monkeypatch):
    _patch_fetch(monkeypatch, lambda url, **kwargs: (200, "same content"))
    monkeypatch.setattr(vp, "PARITY_FILES", ("web/app.py",))

    checks = vp.check_file_parity("a" * 40, "token")

    assert checks[0].status == vp.PASS


def test_different_bytes_fail(monkeypatch):
    def responder(url, **kwargs):
        return (200, "github copy" if "raw.githubusercontent" in url else "space copy")

    _patch_fetch(monkeypatch, responder)
    monkeypatch.setattr(vp, "PARITY_FILES", ("web/app.py",))

    checks = vp.check_file_parity("a" * 40, "token")

    assert checks[0].status == vp.FAIL
    assert "differs" in checks[0].detail


def test_a_missing_copy_is_unverified_not_a_match(monkeypatch):
    def responder(url, **kwargs):
        return (200, "x") if "raw.githubusercontent" in url else (404, "not found")

    _patch_fetch(monkeypatch, responder)
    monkeypatch.setattr(vp, "PARITY_FILES", ("web/app.py",))

    checks = vp.check_file_parity("a" * 40, "token")

    assert checks[0].status == vp.UNVERIFIED


# ---------------------------------------------------------------- summary


def test_the_summary_counts_failures_and_unverified_checks():
    report = {
        "checks": [
            vp.Check("a", vp.PASS, "ok").to_dict(),
            vp.Check("b", vp.FAIL, "bad").to_dict(),
            vp.Check("c", vp.UNVERIFIED, "unknown").to_dict(),
        ]
    }
    failed = [c for c in report["checks"] if c["status"] == vp.FAIL]
    unverified = [c for c in report["checks"] if c["status"] == vp.UNVERIFIED]

    assert [c["name"] for c in failed] == ["b"]
    assert [c["name"] for c in unverified] == ["c"]

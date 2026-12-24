"""A key from a notepad has no owner until a service answers for it.

Only status codes are reported: the value, its length and its prefix must never
reach the response, and the candidate hosts are fixed in code so this cannot be
turned into an arbitrary request.
"""

from __future__ import annotations

import io
import sys
import urllib.error
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from genesis_protocol.integrations import secret_identify


class Ok:
    status = 200

    def read(self):
        return b"{}"

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _http(code):
    return urllib.error.HTTPError("https://x", code, "e", {}, io.BytesIO(b""))


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for name in ("NGROQ_API_KEY", "GEVEN_API_KEY", "NOT_A_SECRET"):
        monkeypatch.delenv(name, raising=False)
    yield


def _by_service(accepted=(), rejected=(), unreachable=()):
    def fake(service, key, timeout):
        if service in accepted:
            return {"service": service, "status": 200, "outcome": "accepted"}
        if service in rejected:
            return {"service": service, "status": 401, "outcome": "rejected"}
        if service in unreachable:
            return {"service": service, "status": None, "outcome": "unreachable"}
        return {"service": service, "status": 404, "outcome": "http 404"}
    return fake


def test_a_name_without_a_secret_is_not_probed(monkeypatch):
    monkeypatch.setattr(secret_identify, "_attempt",
                        lambda *a, **k: pytest.fail("must not call without a key"))
    report = secret_identify.identify("NGROQ_API_KEY")
    assert report["present"] is False and report["verdict"] == "unknown"


def test_only_secret_shaped_names_are_testable():
    assert secret_identify.is_testable_name("GEVEN_API_KEY")
    assert secret_identify.is_testable_name("NGROQ_TOKEN")
    assert not secret_identify.is_testable_name("PATH")
    assert not secret_identify.is_testable_name("../ETC_PASSWD_KEY")
    assert not secret_identify.is_testable_name("lowercase_KEY")


def test_one_acceptor_names_the_service(monkeypatch):
    monkeypatch.setenv("NGROQ_API_KEY", "gsk_value_that_must_not_appear")
    monkeypatch.setattr(secret_identify, "_attempt", _by_service(accepted=("groq",)))
    report = secret_identify.identify("NGROQ_API_KEY")
    assert report["verdict"] == "groq"
    assert "gsk_value_that_must_not_appear" not in str(report)


def test_rejections_do_not_claim_a_provider(monkeypatch):
    monkeypatch.setenv("GEVEN_API_KEY", "xyz")
    monkeypatch.setattr(secret_identify, "_attempt", _by_service(rejected=("openai", "groq")))
    report = secret_identify.identify("GEVEN_API_KEY")
    assert report["verdict"] == "unknown"
    assert "expired" in report["reason"]


def test_nothing_reachable_is_not_success(monkeypatch):
    monkeypatch.setenv("GEVEN_API_KEY", "xyz")
    monkeypatch.setattr(secret_identify, "_attempt",
                        _by_service(unreachable=tuple(secret_identify.CANDIDATES)))
    report = secret_identify.identify("GEVEN_API_KEY")
    assert report["verdict"] == "unknown"
    assert "could be reached" in report["reason"]


def test_two_acceptors_are_reported_as_ambiguous(monkeypatch):
    monkeypatch.setenv("GEVEN_API_KEY", "xyz")
    monkeypatch.setattr(secret_identify, "_attempt", _by_service(accepted=("groq", "nvidia")))
    report = secret_identify.identify("GEVEN_API_KEY")
    assert report["verdict"] == "ambiguous"


def test_the_candidate_hosts_are_fixed():
    """No user-supplied URL can reach this module."""
    for url, style in secret_identify.CANDIDATES.values():
        assert url.startswith("https://")
        assert style in {"bearer", "anthropic", "url"}
    assert len(secret_identify.CANDIDATES) >= 15


def test_the_route_is_owner_only():
    from web import app as appmod
    appmod.app.config["TESTING"] = True
    with appmod.app.test_client() as client:
        assert client.get("/api/secrets/identify?name=NGROQ_API_KEY").status_code == 401
        with client.session_transaction() as sess:
            sess["user_id"] = 2
        assert client.get("/api/secrets/identify?name=NGROQ_API_KEY").status_code == 403

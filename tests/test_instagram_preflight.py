"""Preflight and read-only account verification.

Each test states the failure it prevents: a live publish attempted with a token
that is missing, expired or belongs to a different account; a caption Meta will
reject; media Meta cannot fetch; a publish that happens while the owner is
checking whether it would.
"""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from genesis_protocol.instagram import (
    AccountRegistry,
    ApprovalGate,
    InstagramAccount,
    InstagramError,
    InstagramService,
    MediaItem,
    PermissionDeniedError,
    Post,
    PostKind,
    TokenUnavailableError,
    memory_audit,
)
from genesis_protocol.instagram.calendar import ContentCalendar
from genesis_protocol.instagram.dedupe import PublishLedger
from genesis_protocol.instagram.preflight import account_ready, preflight
from genesis_protocol.instagram.probe import probe_connection, refresh_long_lived_token

NOW = datetime.now(UTC)
TOKEN = "EAAG-super-secret-token"
IMG = "https://cdn.example.com/a.jpg"
IMG2 = "https://cdn.example.com/b.jpg"
SECRET = "approval-secret"


class FakeGraph:
    """A GraphClient stand-in: records calls, replays one profile."""

    def __init__(self, profile=None, quota=None, error=None):
        self.profile = profile or {
            "id": "17841400000000001",
            "username": "acme.cafe",
            "account_type": "BUSINESS",
            "media_count": 12,
        }
        self.quota = quota or {"data": [{"quota_usage": 0, "config": {"quota_total": 25}}]}
        self.error = error
        self.calls: list[tuple[str, dict]] = []

    def get(self, path, params=None):
        self.calls.append((path, dict(params or {})))
        if self.error:
            raise self.error
        return dict(self.profile)

    def publishing_limit(self, ig_user_id):
        return dict(self.quota)


def account(**overrides) -> InstagramAccount:
    base = {
        "account_id": "acme-cafe",
        "client_id": "acme",
        "ig_user_id": "17841400000000001",
        "login_type": "instagram_login",
        "token_env": "IG_TOKEN_ACME",
        "token_expires_at": (datetime.now(UTC) + timedelta(days=60)).isoformat().replace("+00:00", "Z"),
        "daily_cap": 25,
    }
    base.update(overrides)
    return InstagramAccount(**base)


def post(kind=PostKind.IMAGE, media=(IMG,), caption="hello", **overrides) -> Post:
    base = {
        "account_id": "acme-cafe",
        "client_id": "acme",
        "kind": kind,
        "caption": caption,
        "media": tuple(MediaItem(url=url) for url in media),
    }
    base.update(overrides)
    return Post(**base)


def make_service(*, accounts=None, env=None, ledger=None, secret=SECRET) -> InstagramService:
    return InstagramService(
        registry=AccountRegistry(accounts or [account()]),
        ledger=ledger or PublishLedger(path=":memory:"),
        calendar=ContentCalendar(path=":memory:"),
        audit=memory_audit(),
        approvals=ApprovalGate(secret=secret) if secret else ApprovalGate(secret=""),
        env=env if env is not None else {"IG_TOKEN_ACME": TOKEN},
        now_fn=lambda: NOW,
    )


def by_name(report, name):
    return next(check for check in report.checks if check.name == name)


# ------------------------------------------------------------ readiness


def test_preflight_passes_for_a_ready_post():
    report = preflight(make_service(), post())

    assert report.ok, report.to_dict()
    assert report.owner_actions() == []
    assert by_name(report, "token").ok
    assert by_name(report, "approval_gate").ok


def test_preflight_never_calls_a_publish_endpoint():
    """The whole point: checking readiness must not create anything."""
    service = make_service()
    preflight(service, post())

    assert service.ledger.snapshot()["published"] == 0
    assert service.calendar.list() == []


def test_preflight_fails_when_the_token_is_missing():
    report = preflight(make_service(env={}), post())

    check = by_name(report, "token")
    assert not check.ok
    assert "IG_TOKEN_ACME" in check.owner_action
    assert not report.ok


def test_preflight_fails_when_the_token_is_expired():
    expired = (NOW - timedelta(days=1)).isoformat().replace("+00:00", "Z")
    report = preflight(make_service(accounts=[account(token_expires_at=expired)]), post())

    check = by_name(report, "token")
    assert not check.ok
    assert "rotate" in check.owner_action


def test_preflight_flags_a_token_inside_the_rotation_window():
    soon = (NOW + timedelta(days=3)).isoformat().replace("+00:00", "Z")
    report = preflight(make_service(accounts=[account(token_expires_at=soon)]), post())

    assert by_name(report, "token").ok
    assert not by_name(report, "token_rotation").ok
    assert not report.ok


def test_preflight_fails_when_the_account_is_disabled():
    report = preflight(make_service(accounts=[account(enabled=False)]), post())

    assert not by_name(report, "account_enabled").ok


def test_preflight_fails_for_an_unknown_account():
    report = preflight(make_service(), post(account_id="someone-else"))

    assert not report.ok
    assert by_name(report, "account").owner_action.startswith("add the account")


def test_preflight_reports_a_duplicate_instead_of_allowing_it():
    ledger = PublishLedger(path=":memory:")
    service = make_service(ledger=ledger)
    the_post = post()
    ledger.record(the_post, post_id="1789", now=NOW)

    # `now` must be injected: the duplicate window is 24h from the wall clock, so
    # comparing a fixed record against the real clock turns this into a time bomb.
    report = preflight(service, the_post, now=NOW)

    assert not by_name(report, "duplicate").ok
    assert not report.ok


def test_preflight_fails_when_the_approval_gate_is_unconfigured():
    report = preflight(make_service(secret=""), post())

    assert not by_name(report, "approval_gate").ok
    assert "IG_APPROVAL_SECRET" in by_name(report, "approval_gate").owner_action


def test_preflight_accepts_a_valid_approval_token():
    service = make_service()
    the_post = post()
    token = service.mint_approval_for(the_post)

    report = preflight(service, the_post, approval_token=token)

    assert by_name(report, "approval_token").ok
    assert report.ok


def test_preflight_rejects_an_approval_token_for_other_content():
    service = make_service()
    token = service.mint_approval_for(post(caption="something else"))

    report = preflight(service, post(), approval_token=token)

    assert not by_name(report, "approval_token").ok


def test_account_ready_ignores_only_the_approval_token_check():
    service = make_service()
    report = preflight(service, post())

    assert account_ready(report) is True

    blocked = preflight(make_service(env={}), post())
    assert account_ready(blocked) is False


# ------------------------------------------------------------- content


def test_preflight_rejects_a_caption_over_the_limit():
    report = preflight(make_service(), post(caption="x" * 2201))

    check = by_name(report, "content")
    assert not check.ok
    assert "2200" in check.detail


def test_preflight_flags_too_many_hashtags():
    report = preflight(make_service(), post(caption=" ".join("#tag" for _ in range(31))))

    assert not by_name(report, "hashtags").ok


def test_preflight_rejects_a_private_media_host():
    report = preflight(
        make_service(),
        post(media=("http://127.0.0.1/a.jpg",)),
        probe_remote=True,
        probe=lambda url: (True, "should not be called"),
    )

    host_check = by_name(report, "media[0].host")
    assert not host_check.ok
    assert "public" in host_check.detail


def test_preflight_probes_media_only_when_asked():
    probed: list[str] = []

    def probe(url):
        probed.append(url)
        return True, "HTTP 200, image/jpeg"

    carousel = post(kind=PostKind.CAROUSEL, media=(IMG, IMG2))
    report = preflight(make_service(), carousel, probe=probe)
    assert probed == []
    assert by_name(report, "media").ok

    report = preflight(make_service(), carousel, probe=probe, probe_remote=True)
    assert probed == [IMG, IMG2]
    assert report.ok


def test_preflight_fails_when_media_is_not_reachable():
    report = preflight(
        make_service(),
        post(),
        probe_remote=True,
        probe=lambda url: (False, "HTTP 404"),
    )

    check = by_name(report, "media[0].reachable")
    assert not check.ok
    assert "publicly reachable" in check.owner_action


# --------------------------------------------------------- connection


def test_probe_connection_reports_the_account_behind_the_token():
    report = probe_connection(make_service(), "acme-cafe", client=FakeGraph(), now=NOW)

    assert report.ok
    assert report.username == "acme.cafe"
    assert report.account_type == "BUSINESS"
    assert report.media_count == 12
    assert report.publishing_limit["data"][0]["quota_usage"] == 0


def test_probe_connection_refuses_a_token_for_another_account():
    other = FakeGraph(profile={"id": "17841400000000099", "username": "not.acme"})

    report = probe_connection(make_service(), "acme-cafe", client=other, now=NOW)

    assert not report.ok
    assert "17841400000000099" in report.error
    assert any("do not publish" in action for action in report.owner_actions)


def test_probe_connection_maps_a_permission_error_to_an_owner_action():
    denied = FakeGraph(error=PermissionDeniedError("missing instagram_content_publish"))

    report = probe_connection(make_service(), "acme-cafe", client=denied, now=NOW)

    assert not report.ok
    assert "instagram_content_publish" in report.owner_actions[0]


def test_probe_connection_never_leaks_the_token():
    report = probe_connection(make_service(), "acme-cafe", client=FakeGraph(), now=NOW)

    assert TOKEN not in json.dumps(report.to_dict())


def test_probe_connection_reports_an_unknown_account():
    report = probe_connection(make_service(), "nobody", client=FakeGraph(), now=NOW)

    assert not report.ok
    assert report.owner_actions


# ------------------------------------------------------ token refresh


def test_refresh_returns_a_new_expiry_and_hides_the_value():
    def http(url):
        assert "grant_type=ig_refresh_token" in url
        return {"access_token": "NEW-SECRET-VALUE", "token_type": "bearer", "expires_in": 5184000}

    refreshed = refresh_long_lived_token(
        account(), env={"IG_TOKEN_ACME": TOKEN}, http=http, now=NOW
    )

    assert refreshed.days_left == pytest.approx(60.0)
    assert refreshed.expires_at == NOW + timedelta(seconds=5184000)
    assert refreshed.token() == "NEW-SECRET-VALUE"
    assert "NEW-SECRET-VALUE" not in repr(refreshed)
    assert "NEW-SECRET-VALUE" not in json.dumps(refreshed.to_dict())


def test_refresh_refuses_a_missing_token():
    with pytest.raises(TokenUnavailableError):
        refresh_long_lived_token(account(), env={}, http=lambda url: {})


def test_refresh_refuses_a_facebook_login_token():
    with pytest.raises(InstagramError, match="facebook_login"):
        refresh_long_lived_token(
            account(login_type="facebook_login", page_id="17841400000000002"),
            env={"IG_TOKEN_ACME": TOKEN},
            http=lambda url: {},
        )


def test_refresh_refuses_a_response_without_a_token():
    with pytest.raises(InstagramError, match="no usable refreshed token"):
        refresh_long_lived_token(
            account(), env={"IG_TOKEN_ACME": TOKEN}, http=lambda url: {"expires_in": 100}
        )

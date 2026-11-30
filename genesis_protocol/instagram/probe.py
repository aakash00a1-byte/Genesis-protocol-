"""Read-only account verification and long-lived token refresh.

Two operations a live deployment needs and that never publish anything:

* ``probe_connection`` asks Meta who the configured token belongs to and
  compares that with the account record. A token for the wrong account is the
  worst failure this module could have, so a mismatch is reported as a failure,
  not a warning.
* ``refresh_long_lived_token`` exchanges a still-valid long-lived token for a
  fresh one before it expires. The new value is returned to the caller that
  explicitly asked for it and is excluded from ``repr`` and ``to_dict``, so a
  status dump can never leak it.

Neither function writes a secret anywhere: storing the refreshed token is an
owner action, performed outside this process.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from .accounts import InstagramAccount
from .client import HOSTS, client_for_account
from .errors import (
    AccountDisabledError,
    InstagramError,
    PermissionDeniedError,
    RateLimitedError,
    TokenExpiredError,
    TokenUnavailableError,
    TransientError,
    UnknownAccountError,
)
from .tokens import resolve_token

HttpFn = Callable[[str, str], dict]

_OWNER_ACTIONS = {
    "token": "rotate the account's access token and store it as the configured secret",
    "permission": (
        "grant the app the instagram_content_publish, instagram_basic and "
        "pages_show_list permissions, then re-issue the token"
    ),
    "rate": "wait for Meta's rate-limit window to reset; do not retry in a loop",
    "transient": "retry later; this is a temporary Meta failure",
    "account": "check that the token belongs to this professional account",
}


@dataclass(frozen=True)
class ConnectionReport:
    """Who the token actually belongs to, and whether it matches the record."""

    account_id: str
    ok: bool
    ig_user_id: str = ""
    username: str = ""
    account_type: str = ""
    media_count: int | None = None
    publishing_limit: dict = field(default_factory=dict)
    error: str = ""
    owner_actions: tuple[str, ...] = ()
    checked_at: str = ""

    def to_dict(self) -> dict:
        return {
            "account_id": self.account_id,
            "ok": self.ok,
            "ig_user_id": self.ig_user_id,
            "username": self.username,
            "account_type": self.account_type,
            "media_count": self.media_count,
            "publishing_limit": dict(self.publishing_limit),
            "error": self.error,
            "owner_actions": list(self.owner_actions),
            "checked_at": self.checked_at,
        }


@dataclass(frozen=True)
class RefreshedToken:
    """A new long-lived token. The value is deliberately absent from repr/dict."""

    account_id: str
    expires_at: datetime
    days_left: float
    _token: str = field(default="", repr=False)

    def token(self) -> str:
        """The value. Call it only to store it in the owner's secret store."""
        return self._token

    def to_dict(self) -> dict:
        return {
            "account_id": self.account_id,
            "expires_at": self.expires_at.isoformat(),
            "days_left": round(self.days_left, 1),
            "token_present": bool(self._token),
        }


def _default_http(url: str) -> dict:
    request = urllib.request.Request(url, method="GET")  # noqa: S310 - fixed Meta host
    try:
        with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        try:
            error = json.loads(body).get("error", {})
        except json.JSONDecodeError:
            error = {}
        raise InstagramError(
            f"Meta returned HTTP {exc.code}: {error.get('message', 'unknown error')}"
        ) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise TransientError(f"could not reach Meta: {exc.__class__.__name__}") from None
    if not isinstance(payload, dict):
        raise InstagramError("Meta returned a non-object payload")
    return payload


def _owner_action_for(exc: Exception) -> str:
    if isinstance(exc, (TokenExpiredError, TokenUnavailableError)):
        return _OWNER_ACTIONS["token"]
    if isinstance(exc, PermissionDeniedError):
        return _OWNER_ACTIONS["permission"]
    if isinstance(exc, RateLimitedError):
        return _OWNER_ACTIONS["rate"]
    if isinstance(exc, TransientError):
        return _OWNER_ACTIONS["transient"]
    if isinstance(exc, AccountDisabledError):
        return "enable the account only if publishing to it is intended"
    return "inspect the Meta error message and fix the account configuration"


def probe_connection(
    service,
    account_id: str,
    *,
    client=None,
    now: datetime | None = None,
) -> ConnectionReport:
    """Ask Meta who this token belongs to. Reads only; creates nothing.

    ``client`` is for callers that already hold one (tests, a CLI that wants to
    reuse a connection); otherwise a client is built from the account's token.
    """
    moment = now or datetime.now(UTC)
    try:
        account = service.registry.get(account_id, require_enabled=False)
    except UnknownAccountError as exc:
        return ConnectionReport(
            account_id=account_id,
            ok=False,
            error=str(exc),
            owner_actions=("add the account to the registry (IG_ACCOUNTS_FILE)",),
            checked_at=moment.isoformat(),
        )

    try:
        client = client if client is not None else client_for_account(account, env=service.env)
        profile = client.get("me", {"fields": "id,username,account_type,media_count"})
    except InstagramError as exc:
        return ConnectionReport(
            account_id=account_id,
            ok=False,
            error=f"{exc.__class__.__name__}: {exc}",
            owner_actions=(_owner_action_for(exc),),
            checked_at=moment.isoformat(),
        )

    returned_id = str(profile.get("id") or "")
    quota: dict = {}
    try:
        quota = client.publishing_limit(account.ig_user_id)
    except InstagramError:
        quota = {}

    if returned_id and returned_id != account.ig_user_id:
        return ConnectionReport(
            account_id=account_id,
            ok=False,
            ig_user_id=returned_id,
            username=str(profile.get("username") or ""),
            account_type=str(profile.get("account_type") or ""),
            publishing_limit=quota,
            error=(
                f"token belongs to ig_user_id {returned_id!r} but the registry "
                f"records {account.ig_user_id!r}"
            ),
            owner_actions=(
                "either point the account record at the token's real account or "
                "store the token for the intended account; do not publish until they agree",
            ),
            checked_at=moment.isoformat(),
        )

    return ConnectionReport(
        account_id=account_id,
        ok=True,
        ig_user_id=returned_id or account.ig_user_id,
        username=str(profile.get("username") or account.username),
        account_type=str(profile.get("account_type") or ""),
        media_count=profile.get("media_count"),
        publishing_limit=quota,
        checked_at=moment.isoformat(),
    )


def refresh_long_lived_token(
    account: InstagramAccount,
    *,
    env: Mapping[str, str] | None = None,
    http: HttpFn | None = None,
    now: datetime | None = None,
) -> RefreshedToken:
    """Exchange a valid long-lived token for a fresh one.

    Meta documents ``GET /refresh_access_token?grant_type=ig_refresh_token`` for
    Instagram Login tokens; a token must still be valid to be refreshed. A
    Facebook Login token is refreshed through the Facebook OAuth exchange, which
    needs the app id and secret, so this function refuses it rather than
    guessing. Nothing is written to disk: the caller stores the new value.
    """
    if account.login_type != "instagram_login":
        raise InstagramError(
            f"account {account.account_id!r}: token refresh is implemented for "
            "instagram_login; refresh a facebook_login token through the Facebook "
            "OAuth exchange (app id + app secret)"
        )
    token = resolve_token(account, env=env)
    getter = http or _default_http
    query = urllib.parse.urlencode(
        {"grant_type": "ig_refresh_token", "access_token": token}
    )
    payload = getter(f"{HOSTS['instagram_login']}/refresh_access_token?{query}")
    new_token = str(payload.get("access_token") or "")
    expires_in = payload.get("expires_in")
    if not new_token or not isinstance(expires_in, int) or expires_in <= 0:
        raise InstagramError("Meta returned no usable refreshed token")
    moment = now or datetime.now(UTC)
    expires_at = moment + timedelta(seconds=expires_in)
    return RefreshedToken(
        account_id=account.account_id,
        expires_at=expires_at,
        days_left=expires_in / 86400.0,
        _token=new_token,
    )


__all__ = [
    "ConnectionReport",
    "RefreshedToken",
    "probe_connection",
    "refresh_long_lived_token",
]

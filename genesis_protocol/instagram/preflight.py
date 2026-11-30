"""Preflight: everything that must hold before a live publish, checked without publishing.

``models.validate_post`` answers "is this post shaped the way Meta requires?".
Preflight answers a different question: "would a live publish of this post
succeed right now?" - token present and not about to expire, approval gate
armed, content not already published, quota left, media actually reachable -
and it never creates a container, so running it against a real account is safe.

Every failed check carries an ``owner_action``: the one thing a human must do.
A preflight that cannot reach a media URL says so and does not guess.
"""
from __future__ import annotations

import ipaddress
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlparse

from .dedupe import DuplicatePostError, fingerprint
from .errors import ApprovalRequiredError, UnknownAccountError, ValidationError
from .models import Post, validate_post
from .tokens import ROTATION_WINDOW_DAYS, inspect_token

#: Meta's documented hashtag limit. Not enforced by ``validate_post`` because
#: hashtags are counted differently (caption text vs entities), so preflight
#: reports it as a warning rather than refusing the post.
MAX_HASHTAGS = 30

ProbeFn = Callable[[str], "tuple[bool, str]"]


@dataclass(frozen=True)
class Check:
    """One readiness check. ``owner_action`` is what to do if it fails."""

    name: str
    ok: bool
    detail: str
    owner_action: str = ""

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "ok": self.ok,
            "detail": self.detail,
            "owner_action": self.owner_action,
        }


@dataclass(frozen=True)
class PreflightReport:
    """The result of a preflight run. ``ok`` is true only when every check passed."""

    account_id: str
    checks: tuple[Check, ...]

    @property
    def ok(self) -> bool:
        return all(check.ok for check in self.checks)

    def blocking(self) -> tuple[Check, ...]:
        return tuple(check for check in self.checks if not check.ok)

    def owner_actions(self) -> list[str]:
        seen: list[str] = []
        for check in self.blocking():
            if check.owner_action and check.owner_action not in seen:
                seen.append(check.owner_action)
        return seen

    def to_dict(self) -> dict:
        return {
            "account_id": self.account_id,
            "ok": self.ok,
            "checks": [check.to_dict() for check in self.checks],
            "owner_actions": self.owner_actions(),
        }


def _default_probe(url: str) -> tuple[bool, str]:
    """Ask the host whether Meta could fetch ``url``. HEAD, then a ranged GET."""
    for method, headers in (("HEAD", {}), ("GET", {"Range": "bytes=0-0"})):
        request = urllib.request.Request(
            url, method=method, headers={"User-Agent": "genesis-preflight/1", **headers}
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310
                ctype = response.headers.get("Content-Type", "unknown type")
                return True, f"HTTP {response.status}, {ctype}"
        except urllib.error.HTTPError as exc:
            if method == "HEAD" and exc.code in (403, 405):
                continue  # host refuses HEAD; try a one-byte GET instead
            return False, f"HTTP {exc.code}"
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            return False, f"unreachable ({exc.__class__.__name__})"
    return False, "unreachable"


def _public_host(url: str) -> tuple[bool, str]:
    parsed = urlparse(url)
    if parsed.scheme != "https":
        return False, "media URL must be https; Meta fetches it over the public internet"
    host = (parsed.hostname or "").strip().lower()
    if not host:
        return False, "media URL has no host"
    if host in ("localhost", "localhost.localdomain") or host.endswith(".local"):
        return False, "media must be on a public host, not a local name"
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return True, ""
    if address.is_private or address.is_loopback or address.is_reserved or address.is_link_local:
        return False, "media must be on a public host, not a private address"
    return True, ""


def content_checks(post: Post) -> list[Check]:
    """Shape checks, delegated to the one validator rather than re-implemented."""
    checks: list[Check] = []
    try:
        validate_post(post)
        checks.append(Check("content", True, "post shape satisfies Meta's documented limits"))
    except ValidationError as exc:
        checks.append(
            Check(
                "content",
                False,
                str(exc),
                "fix the post: " + str(exc),
            )
        )
    tags = post.caption.count("#")
    checks.append(
        Check(
            "hashtags",
            tags <= MAX_HASHTAGS,
            f"{tags} hashtag(s); Meta allows {MAX_HASHTAGS}",
            f"remove {tags - MAX_HASHTAGS} hashtag(s)" if tags > MAX_HASHTAGS else "",
        )
    )
    return checks


def media_checks(post: Post, probe: ProbeFn | None = None) -> list[Check]:
    """Is every media URL something Meta could fetch, from a public https host?"""
    checker = probe or _default_probe
    checks: list[Check] = []
    for index, item in enumerate(post.media):
        public, reason = _public_host(item.url)
        if not public:
            checks.append(
                Check(
                    f"media[{index}].host",
                    False,
                    reason,
                    "host the media on a public https URL",
                )
            )
            continue
        reachable, detail = checker(item.url)
        checks.append(
            Check(
                f"media[{index}].reachable",
                reachable,
                detail,
                "make the media URL publicly reachable, then retry" if not reachable else "",
            )
        )
    return checks


def preflight(
    service,
    post: Post,
    *,
    approval_token: str = "",
    probe_remote: bool = False,
    probe: ProbeFn | None = None,
    now: datetime | None = None,
) -> PreflightReport:
    """Run every readiness check for ``post``. Never creates a container.

    ``probe_remote=False`` skips the network entirely, so the default run is
    safe anywhere. Set it to True when the operator wants to know whether the
    media host is reachable *now*.
    """
    moment = now or datetime.now(UTC)
    checks: list[Check] = []

    try:
        account = service.registry.get(post.account_id, require_enabled=False)
        checks.append(Check("account", True, f"account '{account.account_id}' is registered"))
    except UnknownAccountError as exc:
        checks.append(
            Check(
                "account",
                False,
                str(exc),
                "add the account to the registry (IG_ACCOUNTS_FILE) before publishing",
            )
        )
        return PreflightReport(post.account_id, tuple(checks))

    checks.append(
        Check(
            "account_enabled",
            account.enabled,
            "account is enabled" if account.enabled else "account is disabled",
            "enable the account only if publishing to it is intended",
        )
    )

    info = inspect_token(account, env=service.env, now=moment)
    if not info.present:
        token_detail = f"{account.token_env} is not set"
        token_action = f"set the {account.token_env} secret"
    elif info.expired:
        token_detail = "token is expired"
        token_action = "rotate the token; it is expired"
    else:
        left = f", {info.days_left:.1f}d left" if info.days_left is not None else ""
        token_detail = f"token present{left}"
        token_action = ""
    checks.append(
        Check("token", info.present and not info.expired, token_detail, token_action)
    )
    if info.present and not info.expired:
        checks.append(
            Check(
                "token_rotation",
                not info.needs_rotation,
                f"token has {info.days_left:.1f} day(s) left"
                if info.days_left is not None
                else "no expiry recorded for this token",
                f"refresh the long-lived token; it expires within {ROTATION_WINDOW_DAYS} days"
                if info.needs_rotation
                else "",
            )
        )

    checks.append(
        Check(
            "approval_gate",
            service.approvals.configured,
            "owner approval gate is armed"
            if service.approvals.configured
            else "no approval secret configured",
            "set IG_APPROVAL_SECRET; without it nothing may publish",
        )
    )
    if approval_token:
        try:
            service.approvals.require(approval_token, account.account_id, fingerprint(post))
            checks.append(Check("approval_token", True, "owner approval token is valid for this post"))
        except ApprovalRequiredError as exc:
            checks.append(
                Check(
                    "approval_token",
                    False,
                    str(exc),
                    "ask the owner to approve this exact post and pass the token",
                )
            )

    try:
        service.ledger.assert_not_duplicate(post, now=moment)
        checks.append(Check("duplicate", True, "this content was not published in the window"))
    except DuplicatePostError as exc:
        checks.append(
            Check("duplicate", False, str(exc), "choose different content or wait for the window")
        )

    status = service.status()
    entry = next((a for a in status["accounts"] if a["account_id"] == account.account_id), None)
    if entry is not None:
        used, cap = entry["published_24h"], entry["daily_cap"]
        checks.append(
            Check(
                "quota",
                used < cap,
                f"{used}/{cap} publishes used in the last 24h",
                "wait for the window to roll over" if used >= cap else "",
            )
        )

    checks.extend(content_checks(post))
    checks.extend(media_checks(post, probe=probe) if probe_remote else [
        Check("media", True, f"{len(post.media)} media URL(s) not probed (probe_remote=False)")
    ])
    return PreflightReport(post.account_id, tuple(checks))


def account_ready(report: PreflightReport) -> bool:
    """True when only the approval token stands between the post and publishing."""
    ignored = {"approval_token"}
    return all(check.ok for check in report.checks if check.name not in ignored)


__all__ = [
    "Check",
    "MAX_HASHTAGS",
    "PreflightReport",
    "account_ready",
    "content_checks",
    "media_checks",
    "preflight",
]

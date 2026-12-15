"""Regressions for the Telegram webhook registration script.

The script runs from GitHub Actions (HF free tier cannot reach api.telegram.org).
It is probed with an injected ``_call``, so no network call is made. Pinned
defects:

* a webhook whose URL matches but whose ``last_error_message`` is set must be
  treated as broken and re-registered, not reported as "already correct". That
  early return is what let a 401 loop persist for days;
* when the repo secret is absent but the Space enforces it, the script must say
  so instead of silently re-creating the same 401;
* ``drop_pending_updates`` stays False so a heal never discards user messages.
"""
from __future__ import annotations

import importlib.util
import urllib.error

import pytest
import sys
from pathlib import Path

SCRIPT_PATH = (
    Path(__file__).resolve().parent.parent / "scripts" / "register_telegram_webhook.py"
)
WEBHOOK_URL = "https://genesisno-genesis-automaton.hf.space/api/telegram/webhook"


def _load(monkeypatch, *, hook=""):
    for key in ("TELEGRAM_BOT_TOKEN", "SPACE_URL", "TELEGRAM_WEBHOOK_SECRET"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "test-token")
    if hook:
        monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", hook)
    spec = importlib.util.spec_from_file_location("register_webhook_test", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules["register_webhook_test"] = module
    spec.loader.exec_module(module)
    return module


class _Recorder:
    """Stands in for ``_call``; records setWebhook payloads."""

    def __init__(self, info, setwebhook_ok=True):
        self.info = info
        self.setwebhook_ok = setwebhook_ok
        self.calls = []

    def __call__(self, method, payload=None):
        self.calls.append((method, payload))
        if method == "getWebhookInfo":
            return {"ok": True, "result": self.info}
        if method == "setWebhook":
            if not self.setwebhook_ok:
                return {"ok": False, "description": "rejected"}
            self.info = {
                "url": WEBHOOK_URL,
                "allowed_updates": ["message", "callback_query"],
            }
            return {"ok": True}
        raise AssertionError(f"unexpected method {method}")


def test_matching_url_with_error_is_reregistered(monkeypatch):
    """A matching URL plus last_error must not short-circuit as healthy."""
    module = _load(monkeypatch, hook="s3cret")
    recorder = _Recorder(
        {
            "url": WEBHOOK_URL,
            "allowed_updates": ["message", "callback_query"],
            "last_error_message": "Wrong response from the webhook: 401 UNAUTHORIZED",
        }
    )
    monkeypatch.setattr(module, "_call", recorder)

    assert module.main() == 0
    methods = [m for m, _ in recorder.calls]
    assert "setWebhook" in methods, "must re-register when Telegram reports an error"


def test_healthy_webhook_is_left_alone(monkeypatch):
    """No error and a matching URL -> no setWebhook call."""
    module = _load(monkeypatch, hook="s3cret")
    recorder = _Recorder(
        {
            "url": WEBHOOK_URL,
            "allowed_updates": ["message", "callback_query"],
        }
    )
    monkeypatch.setattr(module, "_call", recorder)

    assert module.main() == 0
    assert [m for m, _ in recorder.calls] == ["getWebhookInfo"]


def test_secret_is_sent_and_pending_updates_kept(monkeypatch):
    """The secret travels as secret_token; pending updates are never dropped."""
    module = _load(monkeypatch, hook="s3cret")
    recorder = _Recorder({"url": ""})
    monkeypatch.setattr(module, "_call", recorder)

    module.main()
    payload = next(p for m, p in recorder.calls if m == "setWebhook")
    assert payload["secret_token"] == "s3cret"
    assert payload["drop_pending_updates"] is False


def test_missing_secret_warns(monkeypatch, capsys):
    """Without the repo secret the script must explain the likely 401."""
    module = _load(monkeypatch)
    recorder = _Recorder({"url": ""})
    monkeypatch.setattr(module, "_call", recorder)

    module.main()
    out = capsys.readouterr().out
    assert "TELEGRAM_WEBHOOK_SECRET is not set" in out
    payload = next(p for m, p in recorder.calls if m == "setWebhook")
    assert "secret_token" not in payload


def test_persistent_error_after_set_fails(monkeypatch):
    """If Telegram still reports an error after setWebhook, exit non-zero."""
    module = _load(monkeypatch, hook="s3cret")

    class _StillBroken(_Recorder):
        def __call__(self, method, payload=None):
            self.calls.append((method, payload))
            if method == "getWebhookInfo":
                return {
                    "ok": True,
                    "result": {
                        "url": WEBHOOK_URL,
                        "last_error_message": "401 UNAUTHORIZED",
                    },
                }
            return {"ok": True}

    recorder = _StillBroken({})
    monkeypatch.setattr(module, "_call", recorder)
    assert module.main() == 1


def test_no_token_exits_nonzero_without_calling_telegram(monkeypatch):
    """Without a bot token the script must fail loudly, not call Telegram."""
    module = _load(monkeypatch)
    monkeypatch.setattr(module, "BOT_TOKEN", "")
    calls: list = []
    monkeypatch.setattr(module, "_call", lambda m, p=None: calls.append((m, p)) or {})

    assert module.main() == 1
    assert calls == []


def test_missing_allowed_updates_is_treated_as_correct(monkeypatch):
    """An empty allowed_updates means "all updates", so it is not a drift."""
    module = _load(monkeypatch, hook="s3cret")
    recorder = _Recorder({"url": WEBHOOK_URL, "allowed_updates": []})
    monkeypatch.setattr(module, "_call", recorder)

    assert module.main() == 0
    assert [m for m, _ in recorder.calls] == ["getWebhookInfo"]


def test_incomplete_allowed_updates_triggers_reregister(monkeypatch):
    """A webhook missing a wanted update type must be re-registered."""
    module = _load(monkeypatch, hook="s3cret")
    recorder = _Recorder({"url": WEBHOOK_URL, "allowed_updates": ["message"]})
    monkeypatch.setattr(module, "_call", recorder)

    assert module.main() == 0
    assert "setWebhook" in [m for m, _ in recorder.calls]


def test_drifted_url_reregisters_with_secret(monkeypatch):
    """A webhook pointing somewhere else is re-registered with the secret."""
    module = _load(monkeypatch, hook="s3cret")
    recorder = _Recorder({"url": "https://elsewhere.invalid/hook"})
    monkeypatch.setattr(module, "_call", recorder)

    assert module.main() == 0
    payload = next(p for m, p in recorder.calls if m == "setWebhook")
    assert payload["url"] == WEBHOOK_URL
    assert payload["secret_token"] == "s3cret"


def test_never_calls_delete_webhook(monkeypatch):
    """deleteWebhook would drop the live relay; the script must never call it."""
    module = _load(monkeypatch, hook="s3cret")
    for info in (
        {"url": ""},
        {"url": WEBHOOK_URL, "allowed_updates": ["message", "callback_query"]},
        {"url": WEBHOOK_URL, "last_error_message": "401 UNAUTHORIZED"},
    ):
        recorder = _Recorder(info)
        monkeypatch.setattr(module, "_call", recorder)
        module.main()
        assert "deleteWebhook" not in [m for m, _ in recorder.calls]


def test_rejected_setwebhook_exits_nonzero(monkeypatch):
    """Telegram rejecting setWebhook must exit non-zero, never a false success."""
    module = _load(monkeypatch, hook="s3cret")
    recorder = _Recorder({"url": ""}, setwebhook_ok=False)
    monkeypatch.setattr(module, "_call", recorder)

    assert module.main() == 1


def test_unreachable_telegram_exits_nonzero(monkeypatch):
    """A network failure on getWebhookInfo must exit non-zero, not crash."""
    module = _load(monkeypatch, hook="s3cret")

    def _boom(method, payload=None):
        raise OSError("network unreachable")

    monkeypatch.setattr(module, "_call", _boom)
    assert module.main() == 1


class TestTransientNetworkRetry:
    """A runner network reset must not fail the job (it blocks owner /approve)."""

    def test_a_reset_is_retried_and_then_succeeds(self, monkeypatch):
        module = _load(monkeypatch)
        monkeypatch.setattr(module.time, "sleep", lambda *_: None)
        calls = []

        def flaky(req, timeout=30):
            calls.append(req)
            if len(calls) < 3:
                raise urllib.error.URLError(ConnectionResetError(104, "reset"))
            return _Resp(b'{"ok": true, "result": {"url": "x"}}')

        monkeypatch.setattr(module.urllib.request, "urlopen", flaky)
        assert module._call("getWebhookInfo")["ok"] is True
        assert len(calls) == 3

    def test_it_gives_up_after_the_attempt_cap(self, monkeypatch):
        module = _load(monkeypatch)
        monkeypatch.setattr(module.time, "sleep", lambda *_: None)
        calls = []

        def always_down(req, timeout=30):
            calls.append(req)
            raise urllib.error.URLError(ConnectionResetError(104, "reset"))

        monkeypatch.setattr(module.urllib.request, "urlopen", always_down)
        with pytest.raises(urllib.error.URLError):
            module._call("getWebhookInfo")
        assert len(calls) == module.CALL_ATTEMPTS

    def test_a_definite_http_answer_is_not_retried(self, monkeypatch):
        module = _load(monkeypatch)
        monkeypatch.setattr(module.time, "sleep", lambda *_: None)
        calls = []

        def unauthorized(req, timeout=30):
            calls.append(req)
            raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, None)

        monkeypatch.setattr(module.urllib.request, "urlopen", unauthorized)
        with pytest.raises(urllib.error.HTTPError):
            module._call("getWebhookInfo")
        assert len(calls) == 1


class _Resp:
    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

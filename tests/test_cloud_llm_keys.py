"""A key that exists is not a key that works.

Both cloud providers were added to the Space as secrets; DeepSeek's secret is
named DEEPSEEKAI_API_KEY while the code read DEEPSEEK_API_KEY, so the provider was
silently unconfigured, and OpenAI's default model (gpt-4o-mini) is not in the
current model list. Both mistakes look like "bad key" from the outside.
"""

from __future__ import annotations

import io
import json
import sys
import urllib.error
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from genesis_protocol.integrations import provider_probe


class FakeResponse:
    def __init__(self, body: bytes):
        self._body = body

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _err(code):
    return urllib.error.HTTPError("https://x", code, "e", {}, io.BytesIO(b""))


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for spec in provider_probe.PROVIDERS.values():
        for name in spec["env"] + spec["model_env"]:
            monkeypatch.delenv(name, raising=False)
    yield


def test_the_deepseek_secret_name_is_understood(monkeypatch):
    monkeypatch.setenv("DEEPSEEKAI_API_KEY", "sk-deep")
    assert provider_probe.api_key("deepseek") == "sk-deep"


def test_the_standard_name_wins(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "primary")
    monkeypatch.setenv("DEEPSEEKAI_API_KEY", "secondary")
    assert provider_probe.api_key("deepseek") == "primary"


def test_no_key_is_reported_without_a_call(monkeypatch):
    monkeypatch.setattr(provider_probe.urllib.request, "urlopen",
                        lambda *a, **k: pytest.fail("must not call without a key"))
    report = provider_probe.probe("openai")
    assert report["configured"] is False and report["ok"] is False


def test_a_working_key_reports_the_models(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-o")
    monkeypatch.setattr(provider_probe.urllib.request, "urlopen",
                        lambda *a, **k: FakeResponse(json.dumps(
                            {"data": [{"id": "gpt-6.3-astra"}, {"id": "gpt-6-luna"}]}).encode()))
    report = provider_probe.probe("openai")
    assert report["ok"] is True
    assert report["model_available"] is True
    assert set(report["models"]) == {"gpt-6.3-astra", "gpt-6-luna"}


def test_a_retired_model_is_named_as_such(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-o")
    monkeypatch.setenv("OPENAI_MODEL", "gpt-4o-mini")
    monkeypatch.setattr(provider_probe.urllib.request, "urlopen",
                        lambda *a, **k: FakeResponse(b'{"data": [{"id": "gpt-6.3-astra"}]}'))
    report = provider_probe.probe("openai")
    assert report["ok"] is True
    assert report["model_available"] is False
    assert "gpt-4o-mini" in report["reason"]


def test_a_rejected_key_says_rejected(monkeypatch):
    monkeypatch.setenv("DEEPSEEKAI_API_KEY", "sk-bad")
    monkeypatch.setattr(provider_probe.urllib.request, "urlopen",
                        lambda *a, **k: (_ for _ in ()).throw(_err(401)))
    report = provider_probe.probe("deepseek")
    assert report["configured"] is True and report["ok"] is False
    assert "rejected" in report["reason"]


def test_an_unreachable_host_is_not_success(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-o")
    monkeypatch.setattr(provider_probe.urllib.request, "urlopen",
                        lambda *a, **k: (_ for _ in ()).throw(TimeoutError("slow")))
    report = provider_probe.probe("openai")
    assert report["ok"] is False
    assert "unreachable" in report["reason"]
    assert "TimeoutError" not in report["reason"]


def test_the_default_openai_model_is_not_a_retired_id():
    """gpt-4o-mini predates the current model list; the default must not be it."""
    assert provider_probe.PROVIDERS["openai"]["default_model"] != "gpt-4o-mini"
    from genesis_protocol.config import OpenAIConfig
    assert OpenAIConfig().default_model == provider_probe.PROVIDERS["openai"]["default_model"]


def test_the_route_requires_a_login():
    from web import app as appmod
    appmod.app.config["TESTING"] = True
    with appmod.app.test_client() as client:
        assert client.get("/api/llm/status").status_code == 401


def test_the_route_reports_each_provider(monkeypatch):
    from web import app as appmod
    appmod.app.config["TESTING"] = True
    monkeypatch.setattr(provider_probe.urllib.request, "urlopen",
                        lambda *a, **k: (_ for _ in ()).throw(_err(401)))
    monkeypatch.setenv("OPENAI_API_KEY", "sk-o")
    monkeypatch.setenv("DEEPSEEKAI_API_KEY", "sk-d")
    with appmod.app.test_client() as client:
        with client.session_transaction() as sess:
            sess["user_id"] = 1
        body = client.get("/api/llm/status?probe=1").get_json()
    assert set(body["providers"]) == {"openai", "deepseek"}
    assert body["providers"]["openai"]["configured"] is True
    assert body["providers"]["deepseek"]["configured"] is True

"""Image generation must tell the truth about a key it cannot exercise.

The voice feature shipped a status page that said "gemini" because a key
existed, while every request timed out. The same mistake here would be "image
generation available" on a rejected key, so this module reports the probe.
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

from genesis_protocol.integrations import pollinations_image as images


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for name in images.KEY_ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    images.reset_probe_cache()
    yield
    images.reset_probe_cache()


class FakeResponse:
    def __init__(self, body: bytes, content_type: str = "image/jpeg"):
        self._body = body
        self.headers = {"Content-Type": content_type, "Retry-After": "45"}

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _http_error(code: int):
    return urllib.error.HTTPError("https://x", code, "err", {"Retry-After": "45"}, io.BytesIO(b""))


def test_the_deployment_secret_name_is_understood(monkeypatch):
    """The key is stored as GIGANTIC_PIKE_API_KEY on the Space."""
    monkeypatch.setenv("GIGANTIC_PIKE_API_KEY", "sk_test_value")
    assert images.is_configured()
    assert "GIGANTIC_PIKE_API_KEY" in images.status()["key_names"]


def test_the_explicit_alias_wins(monkeypatch):
    monkeypatch.setenv("POLLINATIONS_API_KEY", "sk_primary")
    monkeypatch.setenv("GIGANTIC_PIKE_API_KEY", "sk_secondary")
    assert images.api_key() == "sk_primary"


def test_the_status_never_contains_the_key(monkeypatch):
    monkeypatch.setenv("POLLINATIONS_API_KEY", "sk_super_secret_value")
    report = json.dumps(images.status())
    assert "sk_super_secret_value" not in report
    assert report.count("POLLINATIONS_API_KEY") == 1


def test_no_key_is_reported_as_not_configured():
    assert not images.is_configured()
    assert images.probe()["ok"] is False


def test_a_generated_image_comes_back_with_its_metadata(monkeypatch):
    monkeypatch.setenv("POLLINATIONS_API_KEY", "sk_x")
    calls = {}

    def fake_urlopen(request, timeout=0):
        calls["url"] = request.full_url
        calls["auth"] = request.get_header("Authorization")
        return FakeResponse(b"jpeg-bytes")

    monkeypatch.setattr(images.urllib.request, "urlopen", fake_urlopen)
    data, mime, meta = images.generate("a cat in space", width=512, height=512, seed=7)
    assert data == b"jpeg-bytes"
    assert mime == "image/jpeg"
    assert meta["width"] == 512 and meta["model"]
    assert calls["auth"] == "Bearer sk_x"
    assert "a%20cat%20in%20space" in calls["url"]
    assert "width=512" in calls["url"] and "seed=7" in calls["url"]


def test_a_rejected_key_says_so(monkeypatch):
    monkeypatch.setenv("POLLINATIONS_API_KEY", "sk_bad")
    monkeypatch.setattr(images.urllib.request, "urlopen",
                        lambda *a, **k: (_ for _ in ()).throw(_http_error(401)))
    with pytest.raises(images.ImageUnavailable) as err:
        images.generate("cat")
    assert "rejected the key" in str(err.value)


def test_out_of_credits_says_so(monkeypatch):
    monkeypatch.setenv("POLLINATIONS_API_KEY", "sk_x")
    monkeypatch.setattr(images.urllib.request, "urlopen",
                        lambda *a, **k: (_ for _ in ()).throw(_http_error(402)))
    with pytest.raises(images.ImageUnavailable) as err:
        images.generate("cat")
    assert "out of credits" in str(err.value)


def test_rate_limiting_reports_the_retry_window(monkeypatch):
    monkeypatch.setenv("POLLINATIONS_API_KEY", "sk_x")
    monkeypatch.setattr(images.urllib.request, "urlopen",
                        lambda *a, **k: (_ for _ in ()).throw(_http_error(429)))
    with pytest.raises(images.ImageUnavailable) as err:
        images.generate("cat")
    assert "rate limiting" in str(err.value) and "45" in str(err.value)


def test_an_unreachable_host_is_not_reported_as_success(monkeypatch):
    monkeypatch.setenv("POLLINATIONS_API_KEY", "sk_x")

    def boom(*a, **k):
        raise TimeoutError("timed out")

    monkeypatch.setattr(images.urllib.request, "urlopen", boom)
    result = images.probe(force=True)
    assert result["ok"] is False
    assert "unreachable" in result["reason"]
    assert "TimeoutError" not in result["reason"], "an exception name must not reach a response"


def test_a_probe_uses_the_model_list_not_a_paid_generation(monkeypatch):
    monkeypatch.setenv("POLLINATIONS_API_KEY", "sk_x")
    seen = {}

    def fake_urlopen(request, timeout=0):
        seen["url"] = request.full_url
        return FakeResponse(b'[{"name": "m1"}, {"name": "m2"}]', "application/json")

    monkeypatch.setattr(images.urllib.request, "urlopen", fake_urlopen)
    result = images.probe(force=True)
    assert result["ok"] is True
    assert "/image/models" in seen["url"]
    assert "2 image models" in result["reason"]


def test_the_probe_is_cached(monkeypatch):
    monkeypatch.setenv("POLLINATIONS_API_KEY", "sk_x")
    calls = {"n": 0}

    def fake_urlopen(request, timeout=0):
        calls["n"] += 1
        return FakeResponse(b"[]", "application/json")

    monkeypatch.setattr(images.urllib.request, "urlopen", fake_urlopen)
    images.probe(force=True)
    images.probe()
    assert calls["n"] == 1


def test_an_exception_never_becomes_the_response_text(monkeypatch):
    monkeypatch.setenv("POLLINATIONS_API_KEY", "sk_x")

    def boom(*a, **k):
        raise ConnectionResetError("peer reset the connection")

    monkeypatch.setattr(images.urllib.request, "urlopen", boom)
    with pytest.raises(images.ImageUnavailable) as err:
        images.generate("cat")
    assert "ConnectionResetError" not in str(err.value)
    assert "peer reset" not in str(err.value)


def test_prompt_limits_are_enforced_without_a_call(monkeypatch):
    monkeypatch.setenv("POLLINATIONS_API_KEY", "sk_x")
    monkeypatch.setattr(images.urllib.request, "urlopen",
                        lambda *a, **k: pytest.fail("must not call the provider"))
    with pytest.raises(images.ImageUnavailable):
        images.generate("   ")
    with pytest.raises(images.ImageUnavailable):
        images.generate("x" * (images.MAX_PROMPT_CHARS + 1))


def test_dimensions_are_clamped(monkeypatch):
    monkeypatch.setenv("POLLINATIONS_API_KEY", "sk_x")
    monkeypatch.setattr(images.urllib.request, "urlopen", lambda *a, **k: FakeResponse(b"x"))
    _, _, meta = images.generate("cat", width=99999, height=1)
    assert meta["width"] == images.MAX_DIMENSION
    assert meta["height"] == 64


def test_a_non_image_body_is_refused(monkeypatch):
    monkeypatch.setenv("POLLINATIONS_API_KEY", "sk_x")
    monkeypatch.setattr(images.urllib.request, "urlopen",
                        lambda *a, **k: FakeResponse(b"<html>error</html>", "text/html"))
    with pytest.raises(images.ImageUnavailable):
        images.generate("cat")


# --- routes -----------------------------------------------------------------

def test_the_routes_require_a_login():
    from web import app as appmod
    appmod.app.config["TESTING"] = True
    with appmod.app.test_client() as client:
        assert client.get("/api/image/status").status_code == 401
        assert client.post("/api/image/generate", json={"prompt": "cat"}).status_code == 401


def test_the_status_route_reports_the_probe(monkeypatch):
    from web import app as appmod
    appmod.app.config["TESTING"] = True
    monkeypatch.setenv("POLLINATIONS_API_KEY", "sk_x")
    monkeypatch.setattr(images.urllib.request, "urlopen",
                        lambda *a, **k: FakeResponse(b"[]", "application/json"))
    with appmod.app.test_client() as client:
        with client.session_transaction() as sess:
            sess["user_id"] = 1
        body = client.get("/api/image/status?probe=1").get_json()
    assert body["configured"] is True
    assert body["probe"]["ok"] is True


def test_the_generate_route_returns_an_image(monkeypatch):
    from web import app as appmod
    appmod.app.config["TESTING"] = True
    monkeypatch.setenv("POLLINATIONS_API_KEY", "sk_x")
    monkeypatch.setattr(images.urllib.request, "urlopen", lambda *a, **k: FakeResponse(b"jpeg"))
    with appmod.app.test_client() as client:
        with client.session_transaction() as sess:
            sess["user_id"] = 1
        resp = client.post("/api/image/generate", json={"prompt": "a cat"})
    assert resp.status_code == 200
    assert resp.mimetype == "image/jpeg"
    assert resp.data == b"jpeg"


def test_the_generate_route_fails_closed_with_a_readable_reason(monkeypatch):
    from web import app as appmod
    appmod.app.config["TESTING"] = True
    monkeypatch.delenv("POLLINATIONS_API_KEY", raising=False)
    monkeypatch.delenv("GIGANTIC_PIKE_API_KEY", raising=False)
    with appmod.app.test_client() as client:
        with client.session_transaction() as sess:
            sess["user_id"] = 1
        resp = client.post("/api/image/generate", json={"prompt": "a cat"})
    assert resp.status_code == 503
    assert "not configured" in resp.get_json()["error"]

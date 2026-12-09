"""Install-to-home-screen (PWA) contract.

The app ships a manifest and a service worker so a phone can install it
without a store listing. Two things must stay true:

* the manifest and the worker are reachable without a session (a browser
  fetches them before login), and
* the worker caches only same-origin ``/static/`` assets. A cached chat page or
  API body would be readable by the next person who opens the app on a shared
  phone, so that boundary is asserted here, not just documented.
"""

import json
import struct
from pathlib import Path

import pytest

from web.app import app

STATIC = Path(__file__).parent.parent / "web" / "static"


@pytest.fixture
def client():
    app.config.update(TESTING=True)
    with app.test_client() as c:
        yield c


def _png_size(path):
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n", f"{path.name} is not a PNG"
    width, height = struct.unpack(">II", data[16:24])
    return width, height


def test_manifest_is_public_and_parses(client):
    resp = client.get("/manifest.webmanifest")
    assert resp.status_code == 200
    assert "application/manifest+json" in resp.headers["Content-Type"]
    data = json.loads(resp.data)
    for key in ("name", "short_name", "start_url", "display", "icons"):
        assert data[key], f"manifest is missing {key}"
    assert data["display"] == "standalone"


def test_manifest_declares_installable_icons(client):
    data = json.loads(client.get("/manifest.webmanifest").data)
    sizes = {icon["sizes"] for icon in data["icons"]}
    assert {"192x192", "512x512"} <= sizes
    assert any(icon.get("purpose") == "maskable" for icon in data["icons"])

    for icon in data["icons"]:
        path = STATIC / icon["src"].replace("/static/", "")
        assert path.exists(), f"declared icon {icon['src']} does not exist"
        width, height = _png_size(path)
        assert f"{width}x{height}" == icon["sizes"]


def test_service_worker_is_public_with_root_scope(client):
    resp = client.get("/sw.js")
    assert resp.status_code == 200
    assert "application/javascript" in resp.headers["Content-Type"]
    assert resp.headers["Service-Worker-Allowed"] == "/"
    assert resp.headers["Cache-Control"] == "no-cache"


def _worker_code():
    """Worker source with comments stripped, so prose cannot satisfy a check."""
    import re
    source = (STATIC / "sw.js").read_text()
    source = re.sub(r"/\*.*?\*/", "", source, flags=re.S)
    return re.sub(r"//[^\n]*", "", source)


def test_service_worker_only_caches_static_assets():
    code = _worker_code()
    assert "startsWith('/static/')" in code, "worker must restrict caching to /static/"
    assert "req.method !== 'GET'" in code, "worker must ignore non-GET requests"
    assert "/api" not in code, "worker must never touch API traffic"


def test_pages_link_the_manifest_and_register_the_worker(client):
    resp = client.get("/")
    assert resp.status_code == 200
    html = resp.data.decode()
    assert 'rel="manifest" href="/manifest.webmanifest"' in html
    assert 'name="theme-color"' in html
    assert "serviceWorker.register('/sw.js')" in html


def test_manifest_and_worker_need_no_session(client):
    for path in ("/manifest.webmanifest", "/sw.js"):
        resp = client.get(path)
        assert resp.status_code == 200, f"{path} must not redirect to login"
        assert not resp.headers.get("Location")

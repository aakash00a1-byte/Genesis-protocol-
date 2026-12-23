"""The capacity report must tell the truth, and only to the owner's side.

"Memory 93%" started more decisions than any other number in this project, and
it is the easiest number to get wrong: inside a container the cgroup's
``memory.current`` includes reclaimable page cache, so a process that read a lot
of files looks full while it holds almost nothing. The report therefore carries
the breakdown (anon vs file vs reclaimable) and the per-process RSS, so a
capacity decision can be made on evidence instead of on a percentage.

Read-only, and secret-gated: it exposes the process list and the directory
layout, which is not public information.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from web import app as appmod

SECRET = "test-shared-secret"


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", SECRET)
    appmod.app.config["TESTING"] = True
    return appmod.app.test_client()


def test_without_the_secret_it_is_unauthorized(client):
    resp = client.get("/api/debug/resources")
    assert resp.status_code == 401
    assert resp.get_json() == {"ok": False, "error": "unauthorized"}


def test_a_wrong_secret_is_unauthorized(client):
    resp = client.get("/api/debug/resources", headers={"X-Telegram-Bot-Api-Secret-Token": "nope"})
    assert resp.status_code == 401


def test_with_the_secret_it_reports_memory_disk_and_processes(client):
    resp = client.get("/api/debug/resources",
                      headers={"X-Telegram-Bot-Api-Secret-Token": SECRET})
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["ok"] is True
    assert set(body) >= {"memory", "disk", "largest_dirs", "top_processes"}
    assert set(body["memory"]) >= {
        "limit_bytes", "current_bytes", "anon_bytes", "file_bytes",
        "reclaimable_bytes", "used_after_reclaim_bytes",
    }
    assert set(body["disk"]) == {"/", "/app", "/tmp"}
    assert isinstance(body["top_processes"], list)


def test_memory_breakdown_separates_what_is_reclaimable(monkeypatch):
    """A cache-heavy container must not be reported as if the memory were held."""
    def fake_first(*paths):
        mapping = {
            "/sys/fs/cgroup/memory.max": "1000",
            "/sys/fs/cgroup/memory.current": "900",
        }
        return mapping.get(paths[0])

    monkeypatch.setattr(appmod, "_read_first", fake_first)
    monkeypatch.setattr(appmod, "_read_memory_stat",
                        lambda: {"anon": 300, "file": 600, "inactive_file": 550})
    mem = appmod._cgroup_memory()
    assert mem["limit_bytes"] == 1000
    assert mem["current_bytes"] == 900
    assert mem["anon_bytes"] == 300
    assert mem["reclaimable_bytes"] == 550
    assert mem["used_after_reclaim_bytes"] == 350


def test_an_unbounded_cgroup_is_not_reported_as_a_limit(monkeypatch):
    monkeypatch.setattr(appmod, "_read_first",
                        lambda *paths: "max" if "memory.max" in paths[0] else "123")
    mem = appmod._cgroup_memory()
    assert mem["limit_bytes"] is None


def test_the_report_never_echoes_an_exception(client, monkeypatch):
    def boom(*_a, **_k):
        raise RuntimeError("secret-ish internal detail")

    monkeypatch.setattr(appmod, "_largest_dirs", boom)
    resp = client.get("/api/debug/resources",
                      headers={"X-Telegram-Bot-Api-Secret-Token": SECRET})
    assert "secret-ish internal detail" not in resp.get_data(as_text=True)

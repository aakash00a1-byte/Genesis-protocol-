"""What "memory 93%" must not mean.

cgroup v2's ``memory.current`` counts page cache. A container that read a lot of
files therefore reports as almost full while it holds almost nothing, and a gate
that acts on that number refuses work for no reason. The governor must act on
the working set (``current - inactive_file``), and both numbers must be visible
so nobody has to guess which one moved.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from genesis_protocol.bounded.governor import ResourceGovernor
from genesis_protocol.survival import resource_monitor as rm

MB = 1024 * 1024


@pytest.fixture()
def cgroup(tmp_path, monkeypatch):
    """A real temp cgroup 2 directory, so counter and stat share a source."""
    max_file = tmp_path / "memory.max"
    current_file = tmp_path / "memory.current"
    stat_file = tmp_path / "memory.stat"
    monkeypatch.setattr(rm, "CGROUP_V2_MAX", str(max_file))
    monkeypatch.setattr(rm, "CGROUP_V2_CURRENT", str(current_file))
    monkeypatch.setattr(rm, "CGROUP_V1_MAX", str(tmp_path / "absent_v1_max"))
    monkeypatch.setattr(rm, "CGROUP_V1_CURRENT", str(tmp_path / "absent_v1_current"))
    monkeypatch.setattr(rm, "PROC_SELF_CGROUP", str(tmp_path / "absent_cgroup"))

    def write(limit, current, *, anon=None, file=None, inactive=None):
        max_file.write_text(str(limit))
        current_file.write_text(str(current))
        if anon is None:
            stat_file.unlink(missing_ok=True)
            return
        lines = [f"anon {anon}"]
        if file is not None:
            lines.append(f"file {file}")
        if inactive is not None:
            lines.append(f"inactive_file {inactive}")
        stat_file.write_text("\n".join(lines) + "\n")

    return write


@pytest.fixture()
def cache_heavy(cgroup):
    """1 GB limit, 900 MB counter of which 550 MB is reclaimable cache."""
    cgroup(1000 * MB, 900 * MB, anon=300 * MB, file=600 * MB, inactive=550 * MB)


def test_working_set_excludes_reclaimable_cache(cache_heavy):
    detail = rm.container_memory_detail()
    assert detail["limit_bytes"] == 1000 * MB
    assert detail["current_bytes"] == 900 * MB
    assert detail["reclaimable_bytes"] == 550 * MB
    assert detail["working_set_bytes"] == 350 * MB
    assert detail["anon_bytes"] == 300 * MB


def test_a_cache_heavy_container_is_not_reported_as_full(cache_heavy):
    usage = rm.ResourceMonitor().get_memory_usage()
    assert usage["scope"] == "container"
    assert usage["percent"] == pytest.approx(35.0)
    assert usage["current_percent"] == pytest.approx(90.0)
    assert usage["reclaimable_mb"] == pytest.approx(550.0)


def test_without_a_cgroup_our_own_rss_is_used(monkeypatch, tmp_path):
    """No cgroup means no honest limit to divide by - use our own footprint.

    This test used to pin the host fallback, but the host is shared: the Space
    measured 124 GB with this container holding a few hundred megabytes. Our own
    RSS against a configured budget is the figure that can be acted on.
    """
    for name in ("CGROUP_V2_MAX", "CGROUP_V2_CURRENT", "CGROUP_V1_MAX", "CGROUP_V1_CURRENT"):
        monkeypatch.setattr(rm, name, str(tmp_path / f"absent_{name}"))
    usage = rm.ResourceMonitor().get_memory_usage()
    assert usage["scope"] == "process"
    assert usage["total_mb"] == rm.DEFAULT_MEMORY_BUDGET_MB
    assert "host_percent" in usage
    assert "current_percent" not in usage


def test_a_bogus_reclaim_figure_cannot_lower_the_reading(cgroup):
    """A stat file that cannot belong to this counter must not fake free memory."""
    cgroup(1000 * MB, 100 * MB, anon=100 * MB, file=100 * MB, inactive=5000 * MB)
    detail = rm.container_memory_detail()
    assert detail["reclaimable_bytes"] == 0
    assert detail["working_set_bytes"] == 100 * MB


def _governor_with(monkeypatch, memory_usage, disk_percent=40.0):
    """Drive the real governor path: it reads the monitor, not a test dict."""
    stats = {"cpu_percent": 5.0, "memory": memory_usage, "disk": {"percent": disk_percent}}
    fake = type("M", (), {"get_all_stats": staticmethod(lambda: stats)})()
    monkeypatch.setattr(rm, "get_resource_monitor", lambda: fake)
    return ResourceGovernor().evaluate()


def test_the_governor_acts_on_the_working_set(cache_heavy, monkeypatch):
    state = _governor_with(monkeypatch, rm.ResourceMonitor().get_memory_usage())
    assert state.mode == "normal", state.reasons


def test_the_governor_still_refuses_when_the_working_set_is_high(cgroup, monkeypatch):
    cgroup(1000 * MB, 950 * MB, anon=940 * MB, inactive=10 * MB)
    state = _governor_with(monkeypatch, rm.ResourceMonitor().get_memory_usage())
    assert state.mode == "minimal"
    assert any("memory" in r for r in state.reasons)


def test_capabilities_publishes_both_numbers():
    from web import app as appmod

    appmod.app.config["TESTING"] = True
    with appmod.app.test_client() as client:
        body = client.get("/api/capabilities").get_json()
    resources = body["resources"]
    assert resources["available"] is True
    assert "percent" in resources["memory"]
    assert "percent" in resources["disk"]

"""A shared host's memory is not our memory.

The Space reported "memory at 90.7%" while holding a few hundred megabytes:
``psutil.virtual_memory()`` reads /proc/meminfo, which in a container without a
cgroup limit is the *host's* RAM — 124 GB, shared with every other tenant. The
governor then refused work it had no reason to refuse.

The only figure this deployment can act on is its own: the process tree's RSS
against a configured budget, and the bytes it wrote against a disk budget. The
host's numbers stay visible as ``host_percent`` so nobody loses the context.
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
def no_cgroup(tmp_path, monkeypatch):
    """No usable cgroup, so the old code would have fallen back to the host."""
    for name, leaf in (("CGROUP_V2_MAX", "abs_max"), ("CGROUP_V2_CURRENT", "abs_cur"),
                       ("CGROUP_V1_MAX", "abs_v1_max"), ("CGROUP_V1_CURRENT", "abs_v1_cur")):
        monkeypatch.setattr(rm, name, str(tmp_path / leaf))
    monkeypatch.setattr(rm, "PROC_SELF_CGROUP", str(tmp_path / "absent"))
    monkeypatch.delenv(rm.MEMORY_BUDGET_ENV, raising=False)
    monkeypatch.delenv(rm.DISK_BUDGET_ENV, raising=False)


def test_our_own_memory_is_reported_not_the_hosts(no_cgroup, monkeypatch):
    monkeypatch.setattr(rm, "process_tree_rss", lambda: 350 * MB)
    usage = rm.ResourceMonitor().get_memory_usage()
    assert usage["scope"] == "process"
    assert usage["used_mb"] == pytest.approx(350.0, abs=0.5)
    assert usage["total_mb"] == rm.DEFAULT_MEMORY_BUDGET_MB
    assert usage["percent"] == pytest.approx(350 / 2048 * 100, abs=0.2)
    assert "host_percent" in usage


def test_the_memory_budget_is_configurable(no_cgroup, monkeypatch):
    monkeypatch.setenv(rm.MEMORY_BUDGET_ENV, "512")
    monkeypatch.setattr(rm, "process_tree_rss", lambda: 256 * MB)
    usage = rm.ResourceMonitor().get_memory_usage()
    assert usage["total_mb"] == 512.0
    assert usage["percent"] == pytest.approx(50.0, abs=0.1)


@pytest.mark.parametrize("bad", ["", "0", "-5", "not-a-number"])
def test_a_bad_budget_falls_back_to_the_default(no_cgroup, monkeypatch, bad):
    monkeypatch.setenv(rm.MEMORY_BUDGET_ENV, bad)
    monkeypatch.setattr(rm, "process_tree_rss", lambda: 100 * MB)
    usage = rm.ResourceMonitor().get_memory_usage()
    assert usage["total_mb"] == rm.DEFAULT_MEMORY_BUDGET_MB


def test_the_process_tree_rss_adds_children(monkeypatch):
    class Fake:
        def __init__(self, rss, children=()):
            self._rss = rss
            self._children = list(children)

        def memory_info(self):
            return type("M", (), {"rss": self._rss})()

        def children(self, recursive=True):
            return list(self._children)

    me = Fake(100 * MB, [Fake(50 * MB), Fake(25 * MB)])
    monkeypatch.setattr(rm.psutil, "Process", lambda: me)
    assert rm.process_tree_rss() == 175 * MB


def test_our_own_disk_footprint_is_measured(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    (data / "a.bin").write_bytes(b"x" * 1000)
    (data / "b.bin").write_bytes(b"y" * 500)
    monkeypatch.setattr(rm, "OWN_DISK_PATHS", (str(data),))
    assert rm.own_disk_bytes() == 1500


def test_the_disk_report_uses_our_footprint(no_cgroup, tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    (data / "big.bin").write_bytes(b"z" * 1024 * 1024)  # 1 MB
    monkeypatch.setattr(rm, "OWN_DISK_PATHS", (str(data),))
    disk = rm.ResourceMonitor().get_disk_usage()
    assert disk["scope"] == "process"
    assert disk["used_gb"] == pytest.approx(1 / 1024, abs=1e-6)
    assert disk["total_gb"] == rm.DEFAULT_DISK_BUDGET_GB
    assert "host_percent" in disk


def test_a_full_host_does_not_gate_our_work(no_cgroup, monkeypatch):
    """The regression: host at 95% while we hold 200 MB must not block work."""
    monkeypatch.setattr(rm, "process_tree_rss", lambda: 200 * MB)
    monkeypatch.setattr(rm, "own_disk_bytes", lambda *a, **k: 100 * MB)
    stats = rm.ResourceMonitor().get_all_stats()

    class FakeHost:
        total = 130 * 1024**3
        used = int(0.95 * total)
        available = total - used
        percent = 95.0

    monkeypatch.setattr(rm.psutil, "virtual_memory", lambda: FakeHost())
    monkeypatch.setattr(rm.psutil, "disk_usage",
                        lambda _p: type("D", (), {"total": 1_700 * 1024**3,
                                                  "used": int(1_700 * 1024**3 * 0.95),
                                                  "free": 1, "percent": 95.0})())
    fake = type("M", (), {"get_all_stats": staticmethod(lambda: stats)})()
    monkeypatch.setattr(rm, "get_resource_monitor", lambda: fake)
    state = ResourceGovernor().evaluate()
    assert state.mode == "normal", state.reasons


def test_real_pressure_in_our_own_memory_still_refuses(no_cgroup, monkeypatch):
    monkeypatch.setenv(rm.MEMORY_BUDGET_ENV, "1024")
    monkeypatch.setattr(rm, "process_tree_rss", lambda: 1000 * MB)
    monkeypatch.setattr(rm, "own_disk_bytes", lambda *a, **k: 1 * MB)
    stats = rm.ResourceMonitor().get_all_stats()
    fake = type("M", (), {"get_all_stats": staticmethod(lambda: stats)})()
    monkeypatch.setattr(rm, "get_resource_monitor", lambda: fake)
    state = ResourceGovernor().evaluate()
    assert state.mode in {"minimal", "halted"}
    assert any("memory" in r for r in state.reasons)

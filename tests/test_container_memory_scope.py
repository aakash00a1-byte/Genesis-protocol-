"""Memory pressure must be measured inside the container, not on the host.

``psutil.virtual_memory()`` reads /proc/meminfo, which in a container is the
host's memory. On a shared host that reports the neighbours' usage, so the
governor saw pressure that was not ours and refused optional work permanently.
These tests pin both halves: the cgroup limit is used when it exists, and real
pressure inside the limit is still reported (the fix must not hide it).
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from genesis_protocol.bounded.governor import ResourceGovernor, ResourceReading
from genesis_protocol.survival import resource_monitor as rm


@pytest.fixture
def cgroup(tmp_path, monkeypatch):
    max_file = tmp_path / "memory.max"
    current_file = tmp_path / "memory.current"
    monkeypatch.setattr(rm, "CGROUP_V2_MAX", str(max_file))
    monkeypatch.setattr(rm, "CGROUP_V2_CURRENT", str(current_file))
    monkeypatch.setattr(rm, "CGROUP_V1_MAX", str(tmp_path / "absent_v1_max"))
    monkeypatch.setattr(rm, "CGROUP_V1_CURRENT", str(tmp_path / "absent_v1_current"))

    def write(limit, used):
        max_file.write_text(str(limit))
        current_file.write_text(str(used))

    return write


def test_container_limit_is_used_when_present(cgroup):
    cgroup(16 * 1024**3, 2 * 1024**3)
    used, limit = rm.container_memory()
    assert limit == 16 * 1024**3
    assert used == 2 * 1024**3

    reading = rm.ResourceMonitor().get_memory_usage()
    assert reading["scope"] == "container"
    assert reading["percent"] == pytest.approx(12.5, abs=0.1)


def test_an_unbounded_cgroup_falls_back_to_the_host_reading(cgroup):
    cgroup("max", 2 * 1024**3)
    assert rm.container_memory() is None
    assert rm.ResourceMonitor().get_memory_usage()["scope"] == "host"


def test_missing_cgroup_files_fall_back(tmp_path, monkeypatch):
    monkeypatch.setattr(rm, "CGROUP_V2_MAX", str(tmp_path / "nope1"))
    monkeypatch.setattr(rm, "CGROUP_V2_CURRENT", str(tmp_path / "nope2"))
    monkeypatch.setattr(rm, "CGROUP_V1_MAX", str(tmp_path / "nope3"))
    monkeypatch.setattr(rm, "CGROUP_V1_CURRENT", str(tmp_path / "nope4"))
    assert rm.container_memory() is None


def test_real_pressure_inside_the_limit_is_still_reported(cgroup):
    cgroup(16 * 1024**3, int(15.4 * 1024**3))
    reading = rm.ResourceMonitor().get_memory_usage()
    assert reading["scope"] == "container"
    assert reading["percent"] > 90

    governor = ResourceGovernor(sampler=lambda: ResourceReading(1.0, reading["percent"], 10.0))
    state = governor.evaluate()
    assert state.mode == "minimal", "a genuinely full container must still be refused"
    assert not governor.permits(state.mode, "optional")


def test_headroom_in_the_container_permits_optional_work(cgroup):
    cgroup(16 * 1024**3, 2 * 1024**3)
    reading = rm.ResourceMonitor().get_memory_usage()
    governor = ResourceGovernor(sampler=lambda: ResourceReading(1.0, reading["percent"], 10.0))
    state = governor.evaluate()
    assert state.mode == "normal"
    assert governor.permits(state.mode, "optional")

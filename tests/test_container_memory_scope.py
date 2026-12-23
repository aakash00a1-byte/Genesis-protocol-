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
    # No /proc/self/cgroup entry, so the root constants above are what get read.
    monkeypatch.setattr(rm, "PROC_SELF_CGROUP", str(tmp_path / "absent_cgroup"))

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


def test_an_unbounded_cgroup_falls_back_to_our_own_rss(cgroup):
    """No cgroup limit means the host's figure is the neighbours'. Use our own.

    The Space has no usable cgroup limit: psutil then reported the *host's*
    124 GB at 90%, which is what refused work nobody was short of. Our own RSS is
    the figure we can act on, and the host figure stays visible beside it.
    """
    cgroup("max", 2 * 1024**3)
    assert rm.container_memory() is None
    usage = rm.ResourceMonitor().get_memory_usage()
    assert usage["scope"] == "process"
    assert "host_percent" in usage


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


def test_the_process_own_cgroup_is_preferred_over_the_root(tmp_path, monkeypatch):
    own = tmp_path / "own"
    own.mkdir()
    (own / "memory.max").write_text(str(4 * 1024**3))
    (own / "memory.current").write_text(str(2 * 1024**3))
    proc = tmp_path / "cgroup"
    proc.write_text("0::/own\n")
    monkeypatch.setattr(rm, "PROC_SELF_CGROUP", str(proc))
    monkeypatch.setattr(rm, "CGROUP_ROOT", str(tmp_path))
    monkeypatch.setattr(rm, "CGROUP_V2_MAX", str(tmp_path / "absent_max"))
    monkeypatch.setattr(rm, "CGROUP_V2_CURRENT", str(tmp_path / "absent_current"))
    monkeypatch.setattr(rm, "CGROUP_V1_MAX", str(tmp_path / "absent_v1_max"))
    monkeypatch.setattr(rm, "CGROUP_V1_CURRENT", str(tmp_path / "absent_v1_current"))

    assert rm.own_cgroup_dir() == str(own)
    used, limit = rm.container_memory()
    assert (used, limit) == (2 * 1024**3, 4 * 1024**3)


def test_a_reading_below_one_percent_is_not_trusted_when_the_host_is_busy(cgroup, monkeypatch):
    # A limit/usage pair from different machines reads ~0.8% while the host is
    # at 92%: that must not hide the pressure.
    cgroup(16 * 1024**3, int(0.125 * 1024**3))

    class Host:
        total = 16 * 1024**3
        used = int(15 * 1024**3)
        available = 1024**3
        percent = 92.5

    monkeypatch.setattr(rm.psutil, "virtual_memory", lambda: Host())
    reading = rm.ResourceMonitor().get_memory_usage()
    # The container pair is not trusted, so the reading must not claim it - and
    # it must not claim the host's pressure is ours either.
    assert reading["scope"] != "container"
    assert reading["scope"] == "process"


def test_a_plausible_container_reading_wins_over_the_host(cgroup, monkeypatch):
    cgroup(16 * 1024**3, 4 * 1024**3)

    class Host:
        total = 16 * 1024**3
        used = int(15 * 1024**3)
        available = 1024**3
        percent = 92.5

    monkeypatch.setattr(rm.psutil, "virtual_memory", lambda: Host())
    reading = rm.ResourceMonitor().get_memory_usage()
    assert reading["scope"] == "container"
    assert reading["percent"] == pytest.approx(25.0, abs=0.1)


def test_a_host_sized_limit_is_treated_as_unbounded(cgroup):
    cgroup(2 << 40, 1 << 39)  # 2 TiB limit: this is the host, not a container
    assert rm.container_memory() is None


def test_the_governor_reports_what_the_memory_figure_measured(cgroup):
    from genesis_protocol.survival.resource_monitor import get_resource_monitor

    cgroup(16 * 1024**3, 8 * 1024**3)
    state = ResourceGovernor().evaluate()
    assert state.reading["memory_scope"] == "container"
    assert state.reading["memory_percent"] == pytest.approx(50.0, abs=0.5)


def test_an_unbounded_host_reading_names_its_scope(cgroup):
    cgroup("max", 8 * 1024**3)
    state = ResourceGovernor().evaluate()
    assert state.reading["memory_scope"] == "process"

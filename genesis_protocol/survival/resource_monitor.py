"""Resource Monitor - GLUTEN v3.0 Survival Layer"""

import os
import platform
from datetime import datetime
from typing import Dict, Optional, Tuple

import psutil

# Inside a container ``psutil.virtual_memory()`` reads the host's /proc/meminfo,
# so on a shared host it reports the neighbours' usage and the governor sees
# pressure that is not ours. When a cgroup limit exists, that limit is the
# memory this process can actually exhaust.
CGROUP_V2_MAX = "/sys/fs/cgroup/memory.max"
CGROUP_V2_CURRENT = "/sys/fs/cgroup/memory.current"
CGROUP_V1_MAX = "/sys/fs/cgroup/memory/memory.limit_in_bytes"
CGROUP_V1_CURRENT = "/sys/fs/cgroup/memory/memory.usage_in_bytes"
PROC_SELF_CGROUP = "/proc/self/cgroup"
CGROUP_ROOT = "/sys/fs/cgroup"


def _read_int(path: str) -> Optional[int]:
    try:
        with open(path) as fh:
            raw = fh.read().strip()
    except OSError:
        return None
    if not raw or raw == "max":
        return None
    try:
        return int(raw)
    except ValueError:
        return None


MAX_PLAUSIBLE_LIMIT = 1 << 40  # 1 TiB: above this the cgroup is the host, not a container


def own_cgroup_dir() -> Optional[str]:
    """The cgroup directory that contains this process, from /proc/self/cgroup.

    Reading the cgroup root instead of our own group can pair one machine's
    limit with another's usage, which produces a number that is wrong in the
    unsafe direction (too low). The process's own path avoids that.
    """
    try:
        with open(PROC_SELF_CGROUP) as fh:
            lines = fh.read().splitlines()
    except OSError:
        return None
    for line in lines:
        parts = line.split(":", 2)
        if len(parts) != 3:
            continue
        _, controllers, path = parts
        path = path.strip()
        if controllers == "":  # cgroup v2
            return CGROUP_ROOT + ("/" + path.strip("/") if path.strip("/") else "")
        if "memory" in controllers.split(","):
            return os.path.join(CGROUP_ROOT, "memory", path.strip("/"))
    return None


def container_memory() -> Optional[Tuple[int, int]]:
    """(used_bytes, limit_bytes) from our own cgroup, or None when unbounded."""
    candidates = []
    own = own_cgroup_dir()
    if own:
        candidates += [
            (os.path.join(own, "memory.max"), os.path.join(own, "memory.current")),
            (os.path.join(own, "memory.limit_in_bytes"), os.path.join(own, "memory.usage_in_bytes")),
        ]
    candidates += [(CGROUP_V2_MAX, CGROUP_V2_CURRENT), (CGROUP_V1_MAX, CGROUP_V1_CURRENT)]

    for max_path, current_path in candidates:
        limit = _read_int(max_path)
        used = _read_int(current_path)
        if limit and used is not None and 0 < limit <= MAX_PLAUSIBLE_LIMIT and used <= limit:
            return used, limit
    return None


def _cgroup_stat(current_path: str) -> Dict[str, int]:
    """Parse memory.stat sitting next to the *same* usage counter.

    Reading the counter from one cgroup and the stat from another pairs two
    different processes' numbers, which is how a reading ends up wrong in the
    unsafe direction. Same directory, same cgroup, always.
    """
    path = os.path.join(os.path.dirname(current_path), "memory.stat")
    try:
        with open(path) as fh:
            raw = fh.read()
    except OSError:
        return {}
    out: Dict[str, int] = {}
    for line in raw.splitlines():
        parts = line.split()
        if len(parts) == 2:
            try:
                out[parts[0]] = int(parts[1])
            except ValueError:
                pass
    return out


def _cgroup_candidates():
    """(limit_path, usage_path) pairs to try, our own cgroup first."""
    pairs = []
    own = own_cgroup_dir()
    if own:
        pairs += [
            (os.path.join(own, "memory.max"), os.path.join(own, "memory.current")),
            (os.path.join(own, "memory.limit_in_bytes"), os.path.join(own, "memory.usage_in_bytes")),
        ]
    pairs += [(CGROUP_V2_MAX, CGROUP_V2_CURRENT), (CGROUP_V1_MAX, CGROUP_V1_CURRENT)]
    return pairs


def container_memory_detail() -> Optional[Dict[str, int]]:
    """Memory broken down as the container holds it, or None without a limit.

    ``memory.current`` counts page cache, so a container that read a lot of
    files reports as full while it holds almost nothing. The working set is
    ``current - inactive_file`` (what Kubernetes calls working_set); the reclaim
    figure is memory the kernel will drop under pressure without losing data.
    """
    for max_path, current_path in _cgroup_candidates():
        limit = _read_int(max_path)
        used = _read_int(current_path)
        if not (limit and used is not None and 0 < limit <= MAX_PLAUSIBLE_LIMIT and used <= limit):
            continue
        stat = _cgroup_stat(current_path)
        stat_file = stat.get("file")
        inactive = stat.get("inactive_file")
        anon = stat.get("anon")
        reclaimable = inactive if inactive is not None else (stat_file or 0)
        if reclaimable > used:  # a stat that cannot belong to this counter
            reclaimable = 0
        return {
            "limit_bytes": limit,
            "current_bytes": used,
            "anon_bytes": anon if anon is not None else max(0, used - reclaimable),
            "file_bytes": stat_file if stat_file is not None else reclaimable,
            "reclaimable_bytes": reclaimable,
            "working_set_bytes": max(0, used - reclaimable),
            "stat_available": bool(stat),
        }
    return None


class ResourceMonitor:
    """Monitor system resources in real-time."""
    
    def __init__(self):
        self.start_time = datetime.now()
        self._cpu_samples = []
        self._memory_samples = []
    
    def get_cpu_usage(self) -> float:
        """Get current CPU usage percentage."""
        return psutil.cpu_percent(interval=0.1)
    
    def get_memory_usage(self) -> Dict:
        """Memory this process can exhaust, excluding reclaimable page cache.

        ``percent`` is the working set, which is the figure a gate should act on.
        ``current_percent`` is the raw cgroup counter (cache included), kept so a
        reader can see both and no one has to guess which one moved.
        """
        mem = psutil.virtual_memory()
        detail = container_memory_detail()
        if detail is not None:
            limit = detail["limit_bytes"]
            percent = (detail["working_set_bytes"] / limit) * 100.0
            # A container reading far below the host's while the host is busy
            # means we paired the wrong limit with the wrong usage. Report the
            # higher (host) figure rather than hide pressure we cannot rule out.
            if percent < 1.0 and mem.percent >= 50.0:
                detail = None
        if detail is not None:
            limit = detail["limit_bytes"]
            working = detail["working_set_bytes"]
            mb = 1024 * 1024
            return {
                "total_mb": limit / mb,
                "used_mb": working / mb,
                "available_mb": max(0, limit - working) / mb,
                "percent": (working / limit) * 100.0,
                "scope": "container",
                "current_mb": detail["current_bytes"] / mb,
                "current_percent": (detail["current_bytes"] / limit) * 100.0,
                "anon_mb": detail["anon_bytes"] / mb,
                "reclaimable_mb": detail["reclaimable_bytes"] / mb,
            }
        return {
            "total_mb": mem.total / (1024 * 1024),
            "used_mb": mem.used / (1024 * 1024),
            "available_mb": mem.available / (1024 * 1024),
            "percent": mem.percent,
            "scope": "host",
        }
    
    def get_disk_usage(self) -> Dict:
        """Get disk usage stats."""
        disk = psutil.disk_usage('/')
        return {
            "total_gb": disk.total / (1024**3),
            "used_gb": disk.used / (1024**3),
            "free_gb": disk.free / (1024**3),
            "percent": disk.percent
        }
    
    def get_network_io(self) -> Dict:
        """Get network I/O stats."""
        net = psutil.net_io_counters()
        return {
            "bytes_sent_mb": net.bytes_sent / (1024 * 1024),
            "bytes_recv_mb": net.bytes_recv / (1024 * 1024)
        }
    
    def get_uptime(self) -> str:
        """Get system uptime."""
        boot_time = datetime.fromtimestamp(psutil.boot_time())
        uptime = datetime.now() - boot_time
        return str(uptime).split('.')[0]
    
    def get_all_stats(self) -> Dict:
        """Get all resource stats."""
        return {
            "timestamp": datetime.now().isoformat(),
            "cpu_percent": self.get_cpu_usage(),
            "memory": self.get_memory_usage(),
            "disk": self.get_disk_usage(),
            "network": self.get_network_io(),
            "uptime": self.get_uptime(),
            "platform": platform.system()
        }


_resource_monitor = None


def get_resource_monitor() -> ResourceMonitor:
    global _resource_monitor
    if _resource_monitor is None:
        _resource_monitor = ResourceMonitor()
    return _resource_monitor

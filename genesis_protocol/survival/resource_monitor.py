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


MEMORY_BUDGET_ENV = "GLUTEN_MEMORY_BUDGET_MB"
DISK_BUDGET_ENV = "GLUTEN_DISK_BUDGET_GB"
DEFAULT_MEMORY_BUDGET_MB = 2048.0
DEFAULT_DISK_BUDGET_GB = 5.0
OWN_DISK_PATHS = ("/app/data", "/app/logs", "/tmp/logs", "/tmp")


def _budget(env_name: str, default: float) -> float:
    try:
        value = float(os.environ.get(env_name, "") or default)
    except ValueError:
        return default
    return value if value > 0 else default


def process_tree_rss() -> Optional[int]:
    """Resident memory of this process and its children, in bytes.

    On a shared host with no cgroup limit, ``psutil.virtual_memory()`` reports
    the *host's* RAM, shared with every other tenant, so it can sit at 90%
    while this container holds 200 MB. Our own RSS is the only figure we can act
    on: it is what we can actually free.
    """
    try:
        me = psutil.Process()
        total = me.memory_info().rss
    except Exception:
        return None
    try:
        for child in me.children(recursive=True):
            try:
                total += child.memory_info().rss
            except Exception:
                continue
    except Exception:
        pass
    return total


def own_disk_bytes(paths=None) -> Optional[int]:
    """Bytes this deployment wrote, so a shared host's full disk is not blamed."""
    paths = OWN_DISK_PATHS if paths is None else paths
    seen = set()
    total = 0
    found = False
    for root in paths:
        if not os.path.isdir(root):
            continue
        found = True
        for dirpath, _dirnames, filenames in os.walk(root, onerror=lambda e: None):
            if os.path.realpath(dirpath) in seen:
                continue
            seen.add(os.path.realpath(dirpath))
            for name in filenames:
                try:
                    total += os.lstat(os.path.join(dirpath, name)).st_size
                except OSError:
                    continue
    return total if found else None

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
            # means we paired the wrong limit with the wrong usage. Do not trust
            # it; fall through to our own RSS rather than to the host's number.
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
        budget_mb = _budget(MEMORY_BUDGET_ENV, DEFAULT_MEMORY_BUDGET_MB)
        rss = process_tree_rss()
        if rss is not None:
            used_mb = rss / (1024 * 1024)
            return {
                "total_mb": budget_mb,
                "used_mb": used_mb,
                "available_mb": max(0.0, budget_mb - used_mb),
                "percent": (used_mb / budget_mb) * 100.0,
                "scope": "process",
                "host_percent": mem.percent,
                "budget_env": MEMORY_BUDGET_ENV,
            }
        return {
            "total_mb": mem.total / (1024 * 1024),
            "used_mb": mem.used / (1024 * 1024),
            "available_mb": mem.available / (1024 * 1024),
            "percent": mem.percent,
            "scope": "host",
        }
    
    def get_disk_usage(self) -> Dict:
        """Disk this deployment occupies, against its own budget.

        The host's filesystem is several terabytes and shared, so its percentage
        describes other tenants. What matters here is how much *we* wrote and how
        much room the deployment is allowed to use.
        """
        disk = psutil.disk_usage('/')
        budget_gb = _budget(DISK_BUDGET_ENV, DEFAULT_DISK_BUDGET_GB)
        own = own_disk_bytes()
        if own is not None:
            used_gb = own / (1024**3)
            return {
                "total_gb": budget_gb,
                "used_gb": used_gb,
                "free_gb": max(0.0, budget_gb - used_gb),
                "percent": (used_gb / budget_gb) * 100.0,
                "scope": "process",
                "host_percent": disk.percent,
                "host_total_gb": disk.total / (1024**3),
                "budget_env": DISK_BUDGET_ENV,
            }
        return {
            "total_gb": disk.total / (1024**3),
            "used_gb": disk.used / (1024**3),
            "free_gb": disk.free / (1024**3),
            "percent": disk.percent,
            "scope": "host",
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

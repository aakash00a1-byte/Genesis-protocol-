"""Continuous, bounded background autonomy.

The runner initiates read-only work on a schedule and reports what it did. It
does not gain authority from running unattended: every tick passes the P8 gate,
the emergency kill switch stops it, and a repeated failure halts it until an
owner restarts it.
"""

from genesis_protocol.background.dispatch import (
    DEFAULT_INSTRUCTIONS,
    DispatchPolicy,
    WorkOrderDispatcher,
)
from genesis_protocol.background.runner import (
    BackgroundRunner,
    RunnerStatus,
    autostart,
    background_enabled,
    dispatch_enabled,
    get_background_runner,
)
from genesis_protocol.background.work import (
    READ_ONLY_JOBS,
    PrivilegedJobRefused,
    ReadOnlyWorkSource,
    WorkItem,
)

__all__ = [
    "DEFAULT_INSTRUCTIONS",
    "DispatchPolicy",
    "WorkOrderDispatcher",
    "BackgroundRunner",
    "RunnerStatus",
    "autostart",
    "background_enabled",
    "dispatch_enabled",
    "get_background_runner",
    "READ_ONLY_JOBS",
    "PrivilegedJobRefused",
    "ReadOnlyWorkSource",
    "WorkItem",
]

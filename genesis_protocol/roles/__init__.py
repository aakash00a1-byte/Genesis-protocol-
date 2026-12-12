"""Seven specialist roles bound to the subsystems that already exist.

A role is a named binding - a subsystem to compose, a tool ceiling and a list of
things it must never do - not a new model or a new engine. ``RoleCatalog``
reports what is registered and what is available; ``router`` picks a role for a
task deterministically. The canonical ``AgentPolicy`` and ``ToolRegistry`` still
decide whether any tool runs.
"""
from genesis_protocol.roles.catalog import (
    FORBIDDEN_ROLE_TOOLS,
    ROLES,
    Role,
    get_role,
    role_ids,
)
from genesis_protocol.roles.router import Routing, route
from genesis_protocol.roles.service import RoleCatalog, RoleError, get_role_catalog

__all__ = [
    "FORBIDDEN_ROLE_TOOLS",
    "ROLES",
    "Role",
    "RoleCatalog",
    "RoleError",
    "Routing",
    "get_role",
    "get_role_catalog",
    "role_ids",
    "route",
]

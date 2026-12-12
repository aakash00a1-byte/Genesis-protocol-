"""Report and register the specialist roles against the canonical systems.

The catalog is read-only by nature: it describes roles and, on owner approval,
seeds one identity per role into ``agentic.identity_registry``. It exposes no
method that grants a tool, widens a grant, or marks a role trusted - those stay
with the identity registry and its owner-approval requirement.
"""
from __future__ import annotations

import importlib.util
from typing import Any, Dict, List, Optional

from genesis_protocol.roles import router
from genesis_protocol.roles.catalog import (
    ROLES,
    Role,
    forbidden_grants,
    get_role,
    role_ids,
    unknown_grants,
)


ROOT_NAME = "gluten"
ROOT_ROLE = "gluten"


class RoleError(ValueError):
    """Raised when a role operation is not allowed (fail closed)."""


def _canonical_tool_names() -> List[str]:
    from genesis_protocol.tools.tool_registry import ToolRegistry

    return sorted(tool.name for tool in ToolRegistry().get_all_tools())


def _module_present(dotted: str) -> bool:
    try:
        return importlib.util.find_spec(dotted) is not None
    except (ImportError, ModuleNotFoundError, ValueError):
        return False


class RoleCatalog:
    """What the seven roles are, and which of them exist on this deployment."""

    def __init__(self, identities: Optional[Any] = None, tool_names: Optional[List[str]] = None):
        self._identities = identities
        self._tool_names = tool_names

    @property
    def identities(self) -> Any:
        if self._identities is None:
            from genesis_protocol.agentic.identity_registry import get_identity_registry

            self._identities = get_identity_registry()
        return self._identities

    @property
    def tool_names(self) -> List[str]:
        if self._tool_names is None:
            self._tool_names = _canonical_tool_names()
        return self._tool_names

    # -- read-only reporting --------------------------------------------------

    def _registered(self, role_id: str):
        for agent in self.identities.list_agents():
            if agent.role == role_id:
                return agent
        return None

    def describe(self, role_id: str) -> Optional[Dict[str, Any]]:
        try:
            role: Role = get_role(role_id)
        except KeyError:
            return None
        known = set(self.tool_names)
        agent = self._registered(role.role_id)
        return {
            **role.to_dict(),
            "available": all(_module_present(m) for m in role.backs),
            "missing_modules": [m for m in role.backs if not _module_present(m)],
            "tools_resolved": [t for t in role.tools if t in known],
            "tools_missing": [t for t in role.tools if t not in known],
            "registered": agent is not None,
            "agent_id": agent.agent_id if agent else None,
            "status": agent.status if agent else "unregistered",
        }

    def roles(self) -> List[Dict[str, Any]]:
        return [self.describe(role_id) for role_id in role_ids()]

    def route(self, task: str) -> Dict[str, Any]:
        return router.route(task).to_dict()

    def status(self) -> Dict[str, Any]:
        described = self.roles()
        return {
            "count": len(described),
            "registered": sum(1 for r in described if r["registered"]),
            "available": sum(1 for r in described if r["available"]),
            "roles": [r["role_id"] for r in described],
            "unknown_grants": unknown_grants(self.tool_names),
            "forbidden_grants": forbidden_grants(),
            "read_only": True,
        }

    # -- owner-gated registration --------------------------------------------

    def root_identity(self):
        """The GLUTEN identity the roles hang from, or None."""
        for agent in self.identities.list_agents():
            if agent.role == ROOT_ROLE:
                return agent
        return None

    def tree(self) -> Dict[str, Any]:
        root = self.root_identity()
        children = [r["role_id"] for r in self.roles() if r["registered"]]
        return {
            "root": {
                "name": ROOT_NAME,
                "role": ROOT_ROLE,
                "registered": root is not None,
                "agent_id": root.agent_id if root else None,
                "tools": list(root.tools) if root else [],
            },
            "children": children,
            "agents": (1 if root else 0) + len(children),
        }

    def seed_tree(
        self,
        owner_approved: bool = False,
        owner_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Register GLUTEN as the root and the seven roles beneath it.

        The root holds the union of the role grants, so every child passes the
        registry's subset check and privilege can only narrow downward.
        """
        if not owner_approved:
            raise RoleError("registering the specialist roles requires owner approval")
        root = self.root_identity()
        root_created = False
        if root is None:
            root = self.identities.register(
                name=ROOT_NAME,
                role=ROOT_ROLE,
                owner_id=owner_id,
                tools=sorted({tool for role in ROLES for tool in role.tools}),
                owner_approved=True,
            )
            root_created = True
        result = self.seed(owner_approved=True, owner_id=owner_id, parent_id=root.agent_id)
        return {
            "root": root.agent_id,
            "root_created": root_created,
            "created": result["created"],
            "skipped": result["skipped"],
            "count": len(result["created"]) + (1 if root_created else 0),
            "tree": self.tree(),
        }

    def seed(
        self,
        owner_approved: bool = False,
        owner_id: Optional[int] = None,
        parent_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Register one identity per role. Requires owner approval."""
        if not owner_approved:
            raise RoleError("registering the specialist roles requires owner approval")
        bad = forbidden_grants()
        if bad:
            raise RoleError(f"a role holds a forbidden tool: {bad}")
        missing = unknown_grants(self.tool_names)
        if missing:
            raise RoleError(f"a role names an unknown tool: {missing}")

        created: List[str] = []
        skipped: List[str] = []
        for role in ROLES:
            if self._registered(role.role_id) is not None:
                skipped.append(role.role_id)
                continue
            identity = self.identities.register(
                name=f"role:{role.role_id}",
                role=role.role_id,
                owner_id=owner_id,
                parent_id=parent_id,
                tools=role.tools,
                owner_approved=True,
            )
            created.append(identity.agent_id)
        return {"created": created, "skipped": skipped, "count": len(created)}


_default: Optional[RoleCatalog] = None


def get_role_catalog() -> RoleCatalog:
    """Process-wide role catalog."""
    global _default
    if _default is None:
        _default = RoleCatalog()
    return _default

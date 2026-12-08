"""The capability registry: one honest list of everything Genesis can do.

Three sources already exist and are each correct on their own: the skill
registry, the tool registry and the Flask route table. Nothing here replaces
them - this module *projects* them into one shape so a caller can ask "what can
this system do, and which of it actually works here?" and get a truthful answer.

Rules this module keeps:

* An id is stable and derived from the source (``skill:github``,
  ``tool:web_search``, ``api:POST /api/chat``). It never changes when unrelated
  capabilities are added, so links and history survive.
* Status is computed, never declared. A tool is ``working`` only when
  ``is_available()`` says it can run in this deployment; a skill is
  ``unavailable`` when none of the tools it declares resolve.
* Permission is read from the route decorators themselves, not guessed.
* Nothing is invented. A capability that does not exist does not appear.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

WORKING = "working"
RESTRICTED = "restricted"
UNAVAILABLE = "unavailable"
EXPERIMENTAL = "experimental"

PUBLIC = "public"
USER = "user"
OWNER = "owner"
AGENT = "agent"

_DEFAULT_APP_PATH = Path(__file__).resolve().parents[2] / "web" / "app.py"

# Decorator name -> permission it implies. The strongest match wins.
_ROUTE_PERMISSIONS = (
    ("owner_required", OWNER),
    ("admin_required", OWNER),
    ("agent_required", AGENT),
    ("login_required", USER),
)


class CapabilityKind(str, Enum):
    SKILL = "skill"
    TOOL = "tool"
    API = "api"


@dataclass(frozen=True)
class Capability:
    """One thing the system can do, with the evidence for its status."""

    capability_id: str
    name: str
    kind: str
    category: str
    description: str
    status: str
    permission: str
    version: str = "1.0.0"
    source: str = ""
    dependencies: List[str] = field(default_factory=list)
    missing: List[str] = field(default_factory=list)
    evidence: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "capability_id": self.capability_id,
            "name": self.name,
            "kind": self.kind,
            "category": self.category,
            "description": self.description,
            "status": self.status,
            "permission": self.permission,
            "version": self.version,
            "source": self.source,
            "dependencies": list(self.dependencies),
            "missing": list(self.missing),
            "evidence": self.evidence,
        }


def _tool_capabilities(registry) -> List[Capability]:
    out: List[Capability] = []
    for tool in sorted(registry.get_all_tools(), key=lambda t: t.name):
        name = tool.name
        available = bool(tool.is_available())
        permission = getattr(tool.permission, "value", str(tool.permission))
        out.append(
            Capability(
                capability_id=f"tool:{name}",
                name=name,
                kind=CapabilityKind.TOOL.value,
                category=tool.category,
                description=tool.description,
                status=WORKING if available else UNAVAILABLE,
                permission=permission,
                source="genesis_protocol/tools/tool_registry.py",
                missing=[] if available else ["runtime dependency not present"],
            )
        )
    return out


def _skill_capabilities(skill_registry, tool_registry) -> List[Capability]:
    out: List[Capability] = []
    for skill in sorted(skill_registry.list_all_skills(), key=lambda s: s.name):
        declared = list(skill.tools or [])
        runnable: List[str] = []
        missing: List[str] = []
        restricted = False
        for tool_name in declared:
            tool = tool_registry.get_tool(tool_name)
            if tool is None or not tool.is_available():
                missing.append(tool_name)
                continue
            runnable.append(tool_name)
            if getattr(tool.permission, "value", "") == "restricted":
                restricted = True

        if not declared:
            status = EXPERIMENTAL
        elif not runnable:
            status = UNAVAILABLE
        else:
            status = WORKING

        out.append(
            Capability(
                capability_id=f"skill:{skill.name}",
                name=skill.name,
                kind=CapabilityKind.SKILL.value,
                category=skill.category.value,
                description=skill.description,
                status=status,
                permission=RESTRICTED if restricted else USER,
                version=getattr(skill, "version", "1.0.0"),
                source="genesis_protocol/skills/",
                dependencies=declared,
                missing=missing,
            )
        )
    return out


def _decorator_name(node: ast.AST) -> str:
    """The bare name of a decorator: ``@x``, ``@x(...)`` and ``@app.x`` all give x."""
    if isinstance(node, ast.Call):
        node = node.func
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Name):
        return node.id
    return ""


def _route_decorators(app_path: Path) -> List[Dict[str, Any]]:
    """Every ``@app.route`` in the web app, with the permission it declares.

    Read from the source rather than from the live app so this works without
    importing Flask, and so the permission is the one written next to the route
    instead of a guess about a wrapper object.
    """
    try:
        tree = ast.parse(app_path.read_text())
    except (OSError, SyntaxError):
        return []

    routes: List[Dict[str, Any]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef):
            continue
        route_paths: List[str] = []
        methods: List[str] = []
        permission = PUBLIC
        for dec in node.decorator_list:
            name = _decorator_name(dec)
            for required, level in _ROUTE_PERMISSIONS:
                if name == required:
                    permission = level
            if name != "route" or not isinstance(dec, ast.Call) or not dec.args:
                continue
            arg = dec.args[0]
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                route_paths.append(arg.value)
            for kw in dec.keywords:
                if kw.arg == "methods" and isinstance(kw.value, (ast.List, ast.Tuple)):
                    methods.extend(
                        el.value for el in kw.value.elts
                        if isinstance(el, ast.Constant) and isinstance(el.value, str)
                    )
        if not route_paths:
            continue
        for path in route_paths:
            for verb in sorted({v.upper() for v in (methods or ["GET"])}):
                routes.append({
                    "path": path,
                    "method": verb,
                    "permission": permission,
                    "handler": node.name,
                    "line": node.lineno,
                })
    return routes


def _api_capabilities(app_path: Path) -> List[Capability]:
    out: List[Capability] = []
    for route in _route_decorators(app_path):
        if not route["path"].startswith("/api"):
            continue
        out.append(
            Capability(
                capability_id=f"api:{route['method']} {route['path']}",
                name=route["path"],
                kind=CapabilityKind.API.value,
                category="api",
                description=f"{route['method']} {route['path']} -> {route['handler']}()",
                status=WORKING,
                permission=route["permission"],
                source="web/app.py",
                evidence=f"web/app.py:{route['line']}",
            )
        )
    return out


class CapabilityRegistry:
    """A read-only view over the capabilities the system actually has."""

    def __init__(self, capabilities: Iterable[Capability]):
        seen: Dict[str, Capability] = {}
        duplicates: List[str] = []
        for cap in capabilities:
            if cap.capability_id in seen:
                duplicates.append(cap.capability_id)
                continue
            seen[cap.capability_id] = cap
        self._caps: List[Capability] = sorted(seen.values(), key=lambda c: c.capability_id)
        self.duplicates = sorted(set(duplicates))

    def all(self) -> List[Capability]:
        return list(self._caps)

    def get(self, capability_id: str) -> Optional[Capability]:
        for cap in self._caps:
            if cap.capability_id == capability_id:
                return cap
        return None

    def search(self, query: str = "", kind: str = "", status: str = "",
               category: str = "") -> List[Capability]:
        q = (query or "").strip().lower()
        out = []
        for cap in self._caps:
            if kind and cap.kind != kind:
                continue
            if status and cap.status != status:
                continue
            if category and cap.category != category:
                continue
            if q and q not in cap.name.lower() and q not in cap.description.lower() \
                    and q not in cap.capability_id.lower():
                continue
            out.append(cap)
        return out

    def page(self, query: str = "", kind: str = "", status: str = "",
             category: str = "", offset: int = 0, limit: int = 25) -> Dict[str, Any]:
        """A page of results. Never returns the whole registry at once."""
        matched = self.search(query=query, kind=kind, status=status, category=category)
        offset = max(0, int(offset))
        limit = max(1, min(int(limit), 100))
        window = matched[offset:offset + limit]
        return {
            "total": len(matched),
            "offset": offset,
            "limit": limit,
            "has_more": offset + len(window) < len(matched),
            "items": [c.to_dict() for c in window],
        }

    def facets(self) -> Dict[str, Any]:
        kinds: Dict[str, int] = {}
        statuses: Dict[str, int] = {}
        categories: Dict[str, int] = {}
        for cap in self._caps:
            kinds[cap.kind] = kinds.get(cap.kind, 0) + 1
            statuses[cap.status] = statuses.get(cap.status, 0) + 1
            categories[cap.category] = categories.get(cap.category, 0) + 1
        return {
            "kinds": dict(sorted(kinds.items())),
            "statuses": dict(sorted(statuses.items())),
            "categories": dict(sorted(categories.items())),
        }

    def summary(self) -> Dict[str, Any]:
        facets = self.facets()
        return {
            "total": len(self._caps),
            **facets,
            "duplicates": self.duplicates,
        }


def build_registry(app_path: Optional[Path] = None) -> CapabilityRegistry:
    """Project skills, tools and API routes into one registry."""
    from genesis_protocol.skills import get_skill_registry
    from genesis_protocol.tools.tool_registry import get_tool_registry

    tool_registry = get_tool_registry()
    caps: List[Capability] = list(_tool_capabilities(tool_registry))

    try:
        skill_registry = get_skill_registry()
    except Exception:  # a registry that cannot import contributes nothing
        skill_registry = None
    if skill_registry is not None:
        caps.extend(_skill_capabilities(skill_registry, tool_registry))

    caps.extend(_api_capabilities(app_path or _DEFAULT_APP_PATH))
    return CapabilityRegistry(caps)

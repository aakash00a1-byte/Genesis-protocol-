"""Tool Registry - Genesis Protocol v1.6
Dynamic tool registration and management."""

from typing import Dict, List, Optional, Any, Callable
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
import json
from pathlib import Path
import logging

logger = logging.getLogger("tools.registry")


class ToolPermission(Enum):
    """Tool permission levels."""
    SAFE = "safe"        # Always allowed
    RESTRICTED = "restricted"  # Requires approval
    ADMIN = "admin"      # Admin only


@dataclass
class ToolMetadata:
    """Metadata for a tool."""
    name: str
    description: str
    category: str
    permission: ToolPermission
    parameters: Dict[str, str] = field(default_factory=dict)
    examples: List[str] = field(default_factory=list)
    created_at: datetime = field(default_factory=datetime.now)
    enabled: bool = True


class Tool:
    """Base class for all tools."""
    
    @property
    def name(self) -> str:
        raise NotImplementedError
    
    @property
    def description(self) -> str:
        raise NotImplementedError
    
    @property
    def category(self) -> str:
        return "general"
    
    @property
    def permission(self) -> ToolPermission:
        return ToolPermission.SAFE
    
    @property
    def parameters(self) -> Dict[str, str]:
        return {}
    
    def execute(self, **kwargs) -> Dict[str, Any]:
        raise NotImplementedError
    
    def is_available(self) -> bool:
        """Whether this tool can actually run in this deployment.

        Registering a tool is not the same as being able to run it: a tool
        backed by an external binary is useless when the binary is absent.
        Callers that report capabilities must consult this instead of assuming
        every registered name works.
        """
        return True

    def get_metadata(self) -> ToolMetadata:
        return ToolMetadata(
            name=self.name,
            description=self.description,
            category=self.category,
            permission=self.permission,
            parameters=self.parameters
        )


class CalculatorTool(Tool):
    """Mathematical calculator tool."""
    
    @property
    def name(self) -> str:
        return "calculator"
    
    @property
    def description(self) -> str:
        return "Perform mathematical calculations"
    
    @property
    def category(self) -> str:
        return "utility"
    
    @property
    def parameters(self) -> Dict[str, str]:
        return {"expression": "Math expression (e.g., 2+2, sqrt(16))"}
    
    def execute(self, expression: str) -> Dict[str, Any]:
        from genesis_protocol.tools.safe_math import safe_math_eval
        try:
            result = safe_math_eval(expression)
            return {"success": True, "expression": expression, "result": result}
        except Exception as e:
            return {"success": False, "error": str(e)}


class WebSearchTool(Tool):
    """Web search tool."""
    
    @property
    def name(self) -> str:
        return "web_search"
    
    @property
    def description(self) -> str:
        return "Search the web for information"
    
    @property
    def category(self) -> str:
        return "information"
    
    @property
    def parameters(self) -> Dict[str, str]:
        return {"query": "Search query"}
    
    def execute(self, query: str, limit: int = 5) -> Dict[str, Any]:
        """Real results from Tavily or the key-free providers.

        This used to send "provide 5 concise results" to a model, which both
        crashes (``ProviderChain`` has no ``generate``) and invents the
        results. It now runs the shared search implementation, so a failure is
        reported as one.
        """
        from genesis_protocol.ai.tool_system import search_web
        from genesis_protocol.tools.skill_tools import _run_async

        try:
            result = _run_async(search_web(query, limit))
        except Exception as e:
            return {"success": False, "error": str(e)}
        if not result.success:
            return {"success": False, "query": query, "error": result.error}
        return {"success": True, "query": query, **(result.data or {})}


class NotesTool(Tool):
    """Notes management tool."""
    
    def __init__(self):
        self._notes: Dict[str, Dict] = {}
    
    @property
    def name(self) -> str:
        return "notes"
    
    @property
    def description(self) -> str:
        return "Save and retrieve notes"
    
    @property
    def category(self) -> str:
        return "productivity"
    
    @property
    def parameters(self) -> Dict[str, str]:
        return {
            "action": "save/get/list/delete",
            "key": "Note identifier",
            "content": "Note content (for save)"
        }
    
    def execute(self, action: str, key: str = "", content: str = "",
                user_id: int = 0) -> Dict[str, Any]:
        if not user_id:
            return {"success": False, "error": "notes need a user id"}

        user_notes = self._notes.setdefault(int(user_id), {})

        if action == "save":
            user_notes[key] = {"content": content, "created_at": datetime.now().isoformat()}
            return {"success": True, "message": f"Note '{key}' saved"}
        elif action == "get":
            if key in user_notes:
                return {"success": True, "note": user_notes[key]}
            return {"success": False, "error": f"Note '{key}' not found"}
        elif action == "list":
            return {"success": True, "notes": list(user_notes.keys())}
        elif action == "delete":
            if key in user_notes:
                del user_notes[key]
                return {"success": True, "message": f"Note '{key}' deleted"}
            return {"success": False, "error": f"Note '{key}' not found"}
        return {"success": False, "error": "Unknown action"}


class MemorySearchTool(Tool):
    """Search long-term memory."""
    
    @property
    def name(self) -> str:
        return "memory_search"
    
    @property
    def description(self) -> str:
        return "Search long-term memories"
    
    @property
    def category(self) -> str:
        return "memory"
    
    @property
    def parameters(self) -> Dict[str, str]:
        return {"query": "Search query", "limit": "Max results (default 5)"}
    
    def execute(self, query: str, limit: int = 5, user_id: int = 0) -> Dict[str, Any]:
        try:
            from genesis_protocol.memory import get_long_term_memory
            ltm = get_long_term_memory()
            results = ltm.search(query, user_id=user_id, limit=limit)
            return {
                "success": True,
                "query": query,
                "memories": [{"content": r.content, "category": r.category} for r in results],
                "count": len(results)
            }
        except Exception as e:
            return {"success": False, "error": str(e)}


class TaskManagerTool(Tool):
    """Task management tool."""
    
    @property
    def name(self) -> str:
        return "task_manager"
    
    @property
    def description(self) -> str:
        return "Manage tasks"
    
    @property
    def category(self) -> str:
        return "productivity"
    
    @property
    def parameters(self) -> Dict[str, str]:
        return {
            "action": "create/list/complete/delete",
            "name": "Task name",
            "priority": "Priority 1-10"
        }
    
    def execute(self, action: str, name: str = "", priority: int = 5,
                user_id: int = 0, task_id: str = "") -> Dict[str, Any]:
        """Manage a user's tasks.

        ``create`` and ``complete`` were both broken: ``add_task`` was called
        without its required ``func_name``, and ``update_status`` was called
        with a ``new_status`` keyword and the user id where a task id belongs,
        so neither call could succeed. Both now use the real signatures.
        """
        if not user_id:
            return {"success": False, "error": "task_manager needs a user id"}

        try:
            from genesis_protocol.tasks import TaskQueue, TaskStatus

            queue = TaskQueue()

            if action == "create":
                if not name:
                    return {"success": False, "error": "task name required"}
                new_id = queue.add_task(
                    name=name, func_name="", user_id=user_id, priority=priority
                )
                return {"success": True, "task_id": new_id, "message": f"Task '{name}' created"}

            elif action == "list":
                tasks = queue.get_user_tasks(user_id)
                return {
                    "success": True,
                    "tasks": [{"id": t.id, "name": t.name, "status": t.status.value} for t in tasks]
                }

            elif action == "complete":
                if not task_id:
                    return {"success": False, "error": "task_id required"}
                owned = {t.id for t in queue.get_user_tasks(user_id)}
                if task_id not in owned:
                    return {"success": False, "error": "task not found for this user"}
                queue.update_status(task_id=task_id, status=TaskStatus.COMPLETED)
                return {"success": True, "message": "Task completed"}

            return {"success": False, "error": "Unknown action"}
        except Exception as e:
            return {"success": False, "error": str(e)}


class HistorySearchTool(Tool):
    """Search conversation history."""
    
    @property
    def name(self) -> str:
        return "history_search"
    
    @property
    def description(self) -> str:
        return "Search conversation history"
    
    @property
    def category(self) -> str:
        return "memory"
    
    def execute(self, query: str, limit: int = 5, user_id: int = 0) -> Dict[str, Any]:
        return MemorySearchTool().execute(query, limit, user_id)


class FileReaderTool(Tool):
    """Read files tool."""
    @property
    def permission(self):
        # Reading project files is filesystem access, so it is owner-only
        # rather than SAFE.
        return ToolPermission.RESTRICTED

    
    @property
    def name(self) -> str:
        return "file_reader"
    
    @property
    def description(self) -> str:
        return "Read file contents"
    
    @property
    def category(self) -> str:
        return "utility"
    
    @property
    def parameters(self) -> Dict[str, str]:
        return {"path": "File path (relative to project root)"}
    
    def execute(self, path: str, max_lines: int = 100) -> Dict[str, Any]:
        import os
        try:
            base_path = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
            full_path = os.path.normpath(os.path.join(base_path, path))
            
            if not full_path.startswith(base_path):
                return {"success": False, "error": "Path outside project"}
            
            with open(full_path, 'r') as f:
                content = ''.join(f.readlines()[:max_lines])
            
            return {"success": True, "path": path, "content": content, "lines": len(content.splitlines())}
        except Exception as e:
            return {"success": False, "error": str(e)}


class ImageAnalyzerTool(Tool):
    """Image analysis tool."""
    
    @property
    def name(self) -> str:
        return "image_analyzer"
    
    @property
    def description(self) -> str:
        return "Analyze images"
    
    @property
    def category(self) -> str:
        return "vision"
    
    @property
    def permission(self) -> ToolPermission:
        return ToolPermission.SAFE
    
    def execute(self, image_data: bytes = None, prompt: str = "Describe this image", user_id: int = 0) -> Dict[str, Any]:
        if not image_data:
            return {"success": False, "error": "No image data provided"}
        
        try:
            from genesis_protocol.interaction import get_vision_pipeline
            pipeline = get_vision_pipeline()
            analysis = pipeline.analyze_image(image_data, prompt, user_id)
            
            if analysis:
                return {"success": True, "description": analysis.description, "image_id": analysis.image_id}
            return {"success": False, "error": "Analysis failed"}
        except Exception as e:
            return {"success": False, "error": str(e)}


class SkillRegistryTool(Tool):
    """Read-only discovery tool for the registered Genesis skills."""

    @property
    def name(self) -> str:
        return "skill_registry"

    @property
    def description(self) -> str:
        return "List registered skills or inspect one skill and its runnable tools"

    @property
    def category(self) -> str:
        return "skills"

    @property
    def permission(self) -> ToolPermission:
        return ToolPermission.SAFE

    @property
    def parameters(self) -> Dict[str, str]:
        return {
            "action": "list or inspect (default: list)",
            "skill_name": "Skill identifier required for inspect",
            "category": "Optional category filter for list",
        }

    def execute(self, action: str = "list", skill_name: str = "", category: str = "") -> Dict[str, Any]:
        from genesis_protocol.skills import get_skill_registry
        from genesis_protocol.agentic.skills import SkillRunner

        registry = get_skill_registry()
        action = (action or "list").strip().lower()
        if action == "inspect":
            if not skill_name:
                return {"success": False, "error": "skill_name is required for inspect"}
            info = SkillRunner().resolve(skill_name)
            if not info.get("found"):
                return {"success": False, "error": f"unknown skill '{skill_name}'"}
            skill = registry.get_skill(skill_name)
            info["enabled"] = bool(skill.enabled)
            return {"success": True, "skill": info}
        if action != "list":
            return {"success": False, "error": "action must be 'list' or 'inspect'"}

        skills = []
        for skill in registry.list_all_skills():
            if category and skill.category.value != category:
                continue
            info = SkillRunner().resolve(skill.name)
            info["enabled"] = bool(skill.enabled)
            skills.append(info)
        return {"success": True, "count": len(skills), "skills": skills}


class SkillSearchTool(Tool):
    """Search registered skills by name, description, or category."""

    @property
    def name(self) -> str:
        return "skill_search"

    @property
    def description(self) -> str:
        return "Search the Genesis skill catalog by query and optional category"

    @property
    def category(self) -> str:
        return "skills"

    @property
    def permission(self) -> ToolPermission:
        return ToolPermission.SAFE

    @property
    def parameters(self) -> Dict[str, str]:
        return {"query": "Optional text to match skill name or description", "category": "Optional exact skill category"}

    def execute(self, query: str = "", category: str = "") -> Dict[str, Any]:
        from genesis_protocol.skills import get_skill_registry

        needle = (query or "").strip().casefold()
        matches = []
        for skill in get_skill_registry().list_all_skills():
            if category and skill.category.value != category:
                continue
            haystack = f"{skill.name} {skill.description}".casefold()
            if needle and needle not in haystack:
                continue
            matches.append({
                "skill": skill.name,
                "category": skill.category.value,
                "description": skill.description,
                "enabled": bool(skill.enabled),
                "version": skill.version,
            })
        return {"success": True, "query": query, "category": category, "count": len(matches), "skills": matches}


class SkillHealthTool(Tool):
    """Report actual skill/tool availability without executing skills."""

    @property
    def name(self) -> str:
        return "skill_health"

    @property
    def description(self) -> str:
        return "Report enabled, disabled, runnable and unavailable skill tool counts"

    @property
    def category(self) -> str:
        return "skills"

    @property
    def permission(self) -> ToolPermission:
        return ToolPermission.SAFE

    def execute(self) -> Dict[str, Any]:
        from genesis_protocol.skills import get_skill_registry
        from genesis_protocol.agentic.skills import SkillRunner

        registry = get_skill_registry()
        runner = SkillRunner()
        skills = registry.list_all_skills()
        categories: Dict[str, int] = {}
        runnable = unavailable = 0
        details = []
        for skill in skills:
            info = runner.resolve(skill.name)
            categories[skill.category.value] = categories.get(skill.category.value, 0) + 1
            runnable += len(info["runnable_tools"])
            unavailable += len(info["unavailable_tools"])
            details.append({
                "skill": skill.name,
                "enabled": bool(skill.enabled),
                "runnable_tools": len(info["runnable_tools"]),
                "unavailable_tools": len(info["unavailable_tools"]),
            })
        return {
            "success": True,
            "total_skills": len(skills),
            "enabled_skills": sum(1 for skill in skills if skill.enabled),
            "disabled_skills": sum(1 for skill in skills if not skill.enabled),
            "runnable_tool_links": runnable,
            "unavailable_tool_links": unavailable,
            "categories": categories,
            "skills": details,
        }


class SkillValidateTool(Tool):
    """Read-only structural validator for registered skill definitions."""

    @property
    def name(self) -> str:
        return "skill_validate"

    @property
    def description(self) -> str:
        return "Validate skill metadata, declared tools, dependencies and runtime availability"

    @property
    def category(self) -> str:
        return "skills"

    @property
    def permission(self) -> ToolPermission:
        return ToolPermission.SAFE

    @property
    def parameters(self) -> Dict[str, str]:
        return {"skill_name": "Optional skill identifier; omit to validate all skills"}

    def execute(self, skill_name: str = "") -> Dict[str, Any]:
        from genesis_protocol.skills import get_skill_registry
        from genesis_protocol.agentic.skills import SkillRunner

        skills = get_skill_registry().list_all_skills()
        by_name = {skill.name: skill for skill in skills}
        selected = [by_name[skill_name]] if skill_name in by_name else skills if not skill_name else []
        if skill_name and not selected:
            return {"success": False, "error": f"unknown skill '{skill_name}'", "valid": False}

        runner = SkillRunner()
        reports = []
        for skill in selected:
            issues = []
            if not skill.name.strip():
                issues.append({"code": "empty_name", "severity": "error"})
            if not skill.description.strip():
                issues.append({"code": "empty_description", "severity": "error"})
            if not skill.version.strip():
                issues.append({"code": "empty_version", "severity": "error"})
            if len(skill.tools or []) != len(set(skill.tools or [])):
                issues.append({"code": "duplicate_tool", "severity": "error"})
            if len(skill.dependencies or []) != len(set(skill.dependencies or [])):
                issues.append({"code": "duplicate_dependency", "severity": "error"})
            for dependency in skill.dependencies or []:
                if dependency not in by_name:
                    issues.append({"code": "missing_dependency", "dependency": dependency, "severity": "error"})
            info = runner.resolve(skill.name)
            for missing in info["unavailable_tools"]:
                issues.append({
                    "code": "unavailable_tool",
                    "tool": missing["name"],
                    "reason": missing["reason"],
                    "severity": "warning",
                })
            reports.append({
                "skill": skill.name,
                "valid": not any(issue["severity"] == "error" for issue in issues),
                "enabled": bool(skill.enabled),
                "issues": issues,
            })

        errors = sum(1 for report in reports for issue in report["issues"] if issue["severity"] == "error")
        warnings = sum(1 for report in reports for issue in report["issues"] if issue["severity"] == "warning")
        return {
            "success": True,
            "scope": skill_name or "all",
            "checked": len(reports),
            "valid": errors == 0,
            "error_count": errors,
            "warning_count": warnings,
            "skills": reports,
        }


class SkillDependencyMapTool(Tool):
    """Read-only dependency map for registered skills."""

    @property
    def name(self) -> str:
        return "skill_dependency_map"

    @property
    def description(self) -> str:
        return "Show skill dependencies and reverse dependents without changing registry state"

    @property
    def category(self) -> str:
        return "skills"

    @property
    def permission(self) -> ToolPermission:
        return ToolPermission.SAFE

    @property
    def parameters(self) -> Dict[str, str]:
        return {"skill_name": "Optional skill identifier to inspect"}

    def execute(self, skill_name: str = "") -> Dict[str, Any]:
        from genesis_protocol.skills import get_skill_registry

        skills = get_skill_registry().list_all_skills()
        by_name = {skill.name: skill for skill in skills}
        if skill_name and skill_name not in by_name:
            return {"success": False, "error": f"unknown skill '{skill_name}'"}
        selected = [by_name[skill_name]] if skill_name else skills
        rows = []
        for skill in selected:
            dependencies = list(skill.dependencies or [])
            dependents = sorted(
                candidate.name for candidate in skills
                if skill.name in (candidate.dependencies or [])
            )
            rows.append({
                "skill": skill.name,
                "dependencies": dependencies,
                "dependents": dependents,
                "missing_dependencies": [name for name in dependencies if name not in by_name],
            })
        return {"success": True, "count": len(rows), "skills": rows}


class SkillPackCatalogTool(Tool):
    """Read-only catalog for instruction-only Agent Skill packs."""

    @property
    def name(self) -> str:
        return "skill_pack_catalog"

    @property
    def description(self) -> str:
        return "List or inspect repository-local Agent Skill packs; packs are not executable"

    @property
    def category(self) -> str:
        return "skills"

    @property
    def permission(self) -> ToolPermission:
        return ToolPermission.SAFE

    @property
    def parameters(self) -> Dict[str, str]:
        return {"action": "list or inspect", "skill_name": "Optional pack name for inspect"}

    def execute(self, action: str = "list", skill_name: str = "") -> Dict[str, Any]:
        from genesis_protocol.skills.agent_skill_packs import get_skill_pack_registry

        registry = get_skill_pack_registry()
        action = (action or "list").strip().lower()
        if action == "inspect":
            pack = registry.inspect(skill_name)
            if pack is None:
                return {"success": False, "error": f"unknown skill pack '{skill_name}'"}
            return {"success": True, "pack": pack}
        if action != "list":
            return {"success": False, "error": "action must be 'list' or 'inspect'"}
        packs = registry.list_packs()
        return {"success": True, "count": len(packs), "packs": packs}


class ToolRegistry:
    """Central registry for all tools."""
    
    def __init__(self):
        self._tools: Dict[str, Tool] = {}
        self._metadata: Dict[str, ToolMetadata] = {}
        self._disabled_tools: set = set()
        self._register_builtin_tools()
    
    def _register_builtin_tools(self):
        """Register all built-in tools."""
        tools = [
            CalculatorTool(),
            WebSearchTool(),
            NotesTool(),
            MemorySearchTool(),
            TaskManagerTool(),
            HistorySearchTool(),
            FileReaderTool(),
            ImageAnalyzerTool(),
            SkillRegistryTool(),
            SkillSearchTool(),
            SkillHealthTool(),
            SkillValidateTool(),
            SkillDependencyMapTool(),
            SkillPackCatalogTool(),
        ]
        
        for tool in tools:
            self.register(tool)

        # Names that skills declare (file_read, subprocess, git, docker, ...).
        # Registering them here means a declared tool always resolves to a real
        # implementation instead of silently vanishing.
        from .skill_tools import register_skill_tools

        register_skill_tools(self)
    
    def register(self, tool: Tool):
        """Register a new tool."""
        self._tools[tool.name] = tool
        self._metadata[tool.name] = tool.get_metadata()
        logger.info(f"Registered tool: {tool.name}")
    
    def unregister(self, name: str):
        """Unregister a tool."""
        if name in self._tools:
            del self._tools[name]
            del self._metadata[name]
            logger.info(f"Unregistered tool: {name}")
    
    def enable(self, name: str):
        """Enable a tool."""
        self._disabled_tools.discard(name)
        if name in self._metadata:
            self._metadata[name].enabled = True
    
    def disable(self, name: str):
        """Disable a tool."""
        self._disabled_tools.add(name)
        if name in self._metadata:
            self._metadata[name].enabled = False
    
    def get_tool(self, name: str) -> Optional[Tool]:
        """Get a tool by name."""
        if name in self._disabled_tools:
            return None
        return self._tools.get(name)
    
    def is_enabled(self, name: str) -> bool:
        """Check if a tool is enabled."""
        return name not in self._disabled_tools
    
    def get_all_tools(self) -> List[Tool]:
        """Get all registered tools."""
        return [t for name, t in self._tools.items() if name not in self._disabled_tools]
    
    def get_enabled_tools(self) -> List[ToolMetadata]:
        """Get metadata for enabled tools."""
        return [m for name, m in self._metadata.items() if name not in self._disabled_tools]
    
    def get_tools_by_category(self, category: str) -> List[Tool]:
        """Get tools by category."""
        return [t for t in self.get_all_tools() if t.category == category]
    
    def get_tools_by_permission(self, permission: ToolPermission) -> List[Tool]:
        """Get tools by permission level."""
        return [t for t in self.get_all_tools() if t.permission == permission]
    
    def execute(self, name: str, params: Dict[str, Any]) -> Dict[str, Any]:
        """Execute a tool (raw executor; no permission check)."""
        tool = self.get_tool(name)
        if not tool:
            return {"success": False, "error": f"Tool '{name}' not found or disabled"}

        try:
            result = tool.execute(**params)
            result["tool_used"] = name
            return result
        except Exception as e:
            return {"success": False, "error": str(e), "tool_used": name}

    def execute_authorized(
        self,
        user_id: Optional[int],
        name: str,
        params: Dict[str, Any],
        owner_approved: bool = False,
    ) -> Dict[str, Any]:
        """Execute a tool after a fail-closed policy check.

        Unlike ``execute`` (the raw executor used by internal callers and
        tests), this refuses any tool whose permission is not SAFE unless the
        caller is a configured owner. New code paths that run model-chosen
        tools should use this method.
        """
        tool = self.get_tool(name)
        if tool is None:
            return {"success": False, "error": f"Tool '{name}' not found or disabled", "denied": True}

        from genesis_protocol.agentic.policy import get_agent_policy

        perm = getattr(getattr(tool, "permission", None), "value", None)
        decision = get_agent_policy().authorize_tool(
            user_id, name, permission=perm, owner_approved=owner_approved
        )
        if not decision.allowed:
            return {
                "success": False,
                "error": decision.reason,
                "denied": True,
                "policy": decision.to_dict(),
                "tool_used": name,
            }
        return self.execute(name, params)

# Global singleton
_registry: Optional[ToolRegistry] = None


def get_tool_registry() -> ToolRegistry:
    """Get global tool registry."""
    global _registry
    if _registry is None:
        _registry = ToolRegistry()
    return _registry

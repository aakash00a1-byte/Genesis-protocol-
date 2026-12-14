"""Read-only catalog for repository-local Agent Skill instruction packs.

These packs are instructions, not executable Python skills. The catalog exposes
metadata and content for review while keeping execution explicitly disabled.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any, Dict, List, Optional


class SkillPackRegistry:
    """Discover SKILL.md packs without executing or importing their contents."""

    def __init__(self, root: Optional[Path] = None):
        repo_root = Path(root).resolve() if root else Path(__file__).resolve().parents[2]
        self.root = repo_root / ".agents" / "skills"

    @staticmethod
    def _frontmatter(content: str) -> Dict[str, Any]:
        if not content.startswith("---\n"):
            return {}
        end = content.find("\n---", 4)
        if end < 0:
            return {}
        values: Dict[str, Any] = {}
        current_list: Optional[str] = None
        for line in content[4:end].splitlines():
            if line.startswith("  - ") and current_list:
                values.setdefault(current_list, []).append(line[4:].strip().strip("\"'"))
                continue
            current_list = None
            match = re.match(r"^([a-zA-Z_][a-zA-Z0-9_-]*):\s*(.*)$", line)
            if not match:
                continue
            key, value = match.groups()
            if value in ("|", ">"):
                values[key] = ""
            elif value:
                values[key] = value.strip("\"'")
            else:
                values[key] = []
                current_list = key
        # Fold YAML block scalars used by the repository's skill metadata.
        description_match = re.search(
            r"(?m)^description:\s*[>|]\s*\n((?:^[ \t]+[^\n]*\n?)*)", content[4:end]
        )
        if description_match:
            values["description"] = " ".join(
                part.strip() for part in description_match.group(1).splitlines() if part.strip()
            )
        return values

    def list_packs(self) -> List[Dict[str, Any]]:
        if self.root.is_symlink() or not self.root.is_dir():
            return []
        packs = []
        for file_path in sorted(self.root.glob("*/SKILL.md")):
            try:
                if file_path.is_symlink():
                    continue
                resolved = file_path.resolve(strict=True)
                resolved.relative_to(self.root.resolve(strict=True))
                if not resolved.is_file():
                    continue
                content = resolved.read_text(encoding="utf-8")
                metadata = self._frontmatter(content)
                name = str(metadata.get("name") or file_path.parent.name).strip()
                if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", name):
                    continue
                packs.append({
                    "name": name,
                    "category": "agent_skill_pack",
                    "description": str(metadata.get("description") or "").strip(),
                    "triggers": metadata.get("triggers", []),
                    "source": str(file_path.relative_to(self.root.parent.parent)),
                    "content_sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
                    "status": "instruction_only",
                    "execution_ready": False,
                    "enabled": False,
                    "declared_tools": [],
                    "runnable_tools": [],
                    "unavailable_tools": [],
                })
            except (OSError, UnicodeError, ValueError):
                continue
        return packs

    def inspect(self, name: str) -> Optional[Dict[str, Any]]:
        return next((pack for pack in self.list_packs() if pack["name"] == name), None)


def get_skill_pack_registry() -> SkillPackRegistry:
    return SkillPackRegistry()

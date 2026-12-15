#!/usr/bin/env python3
"""Repeatable, source-only inventory of Genesis web routes and template controls.

This intentionally does not claim that a rendered control works. Browser tests
must verify behavior; this tool reports the static surface that needs testing.
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any


ROUTE_RE = re.compile(r"""@app\.route\(\s*['"]([^'"]+)['"]""")
FEATURE_RE = re.compile(r"""\(\s*['"]([^'"]+)['"]\s*,\s*['"]([^'"]+\.html)['"]\s*\)""")
NAV_RE = re.compile(r"""<a\b(?=[^>]*class=["'][^"']*gx-nav__link)[^>]*href=["']([^"']+)["']""", re.I)


def feature_pages(source: str) -> dict[str, str]:
    match = re.search(r"_FEATURE_PAGES\s*=\s*\[(.*?)\]", source, re.S)
    if not match:
        return {}
    return dict(FEATURE_RE.findall(match.group(1)))


def navigation_links(source: str) -> list[str]:
    return list(dict.fromkeys(NAV_RE.findall(source)))


def template_inventory(path: Path) -> dict[str, Any]:
    source = path.read_text(encoding="utf-8")

    def count(pattern: str) -> int:
        return len(re.findall(pattern, source, re.I))
    return {
        "template": path.name,
        "bytes": len(source.encode("utf-8")),
        "buttons": count(r"<button\b"),
        "forms": count(r"<form\b"),
        "inputs": count(r"<(?:input|textarea|select)\b"),
        "anchors": count(r"<a\b"),
        "canvases": count(r"<canvas\b"),
        "scripts": count(r"<script\b"),
        "inline_handlers": count(r"\bon(?:click|change|submit|input|keydown|keyup)\s*="),
        "data_attributes": count(r"\bdata-[a-z0-9_-]+\s*="),
        "template_includes": re.findall(
            r"{%\s*(?:extends|include)\s+['\"]([^'\"]+)['\"]", source
        ),
    }


def build_report(root: Path) -> dict[str, Any]:
    web = root / "web"
    app_source = (web / "app.py").read_text(encoding="utf-8")
    base_source = (web / "templates" / "base_v4.html").read_text(encoding="utf-8")
    routes = list(dict.fromkeys(ROUTE_RE.findall(app_source)))
    features = feature_pages(app_source)
    nav = navigation_links(base_source)
    all_routes = set(routes) | set(features)
    templates = sorted((web / "templates").glob("*.html"))
    skills_root = root / ".agents" / "skills"
    skill_dirs = sorted(p.name for p in skills_root.iterdir() if p.is_dir()) if skills_root.is_dir() else []
    runtime_domains = [
        "coding", "file_management", "web_browser", "automation",
        "devops", "specialized", "document",
    ]
    return {
        "scope": "static source inventory; not a browser/runtime verification",
        "navigation": {
            "count": len(nav),
            "links": [{"path": path, "route_registered": path in all_routes} for path in nav],
            "unregistered": [path for path in nav if path not in all_routes],
        },
        "routes": {
            "decorated_non_api": [p for p in routes if not p.startswith("/api/")],
            "feature_pages": features,
        },
        "templates": {
            "count": len(templates),
            "controls": [template_inventory(path) for path in templates],
        },
        "skills": {
            "folder_count": len(skill_dirs),
            "folders": skill_dirs,
            "python_runtime_domains": runtime_domains,
            "note": "Markdown instruction packs are not executable runtime integrations.",
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = build_report(args.root.resolve())
    rendered = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    if args.output:
        args.output.write_text(rendered, encoding="utf-8")
    else:
        print(rendered, end="")


if __name__ == "__main__":
    main()

"""Propose a patch with the repo's own provider chain.

The self-improve loop runs every owner order as an OpenHands Cloud conversation.
That cloud has an account-level quota, so a busy account stops the loop dead
even though the repo already holds keys for Gemini, Groq, Cerebras and friends.
This module is the fallback: ask one of those providers for a unified diff, in a
strict format, and hand the diff to the loop's existing gate.

What it deliberately does not do: touch the working tree, run git, open a PR, or
decide whether a patch is good. It returns text, and ``scripts/self_improve.py``
runs the same ``_verify_patch`` + ``land_pr`` path a cloud patch goes through.
A fallback patch is therefore no easier to land than a cloud one, and it is
never merged without the owner.

The output is a *proposal*. Free-tier models write patches that fail tests, and
the gate says so — that is the design, not a defect.
"""
from __future__ import annotations

import asyncio
import os
import re
from dataclasses import dataclass
from pathlib import Path

MAX_PATCH_BYTES = 60_000
MAX_FILES = 6
MAX_CONTEXT_FILES = 6
MAX_CONTEXT_CHARS = 12_000

# A fallback model must not rewrite the pipeline that judges it, or reach for
# credentials. Everything else is fair game, because the gate and the owner
# still decide whether the result lands.
_FORBIDDEN_PREFIXES = (".github/workflows/", ".git/")
_FORBIDDEN_NAMES = re.compile(
    r"(^|/)(\.env(\..*)?|id_rsa|id_ed25519|.*\.pem|.*\.key|secrets\.json)$",
    re.IGNORECASE,
)
_DIFF_BLOCK = re.compile(r"```(?:diff|patch)?\s*\n(.*?)```", re.DOTALL)


class LocalAgentUnavailable(RuntimeError):
    """No provider is configured, so there is nothing to fall back to."""


@dataclass(frozen=True)
class PatchDraft:
    """A proposed patch and where it came from."""

    patch: str
    provider: str = ""
    notes: str = ""


def extract_patch(text: str) -> str | None:
    """The first fenced block that looks like a unified diff, or None."""
    for block in _DIFF_BLOCK.findall(str(text or "")):
        candidate = block.strip("\n")
        if candidate.lstrip().startswith(("diff --git", "--- ", "Index: ")):
            return candidate
    # Some models answer with a bare diff and no fence.
    stripped = str(text or "").strip()
    if stripped.startswith("diff --git"):
        return stripped
    return None


def touched_paths(patch: str) -> list[str]:
    """Repo-relative paths the patch writes, from its ``+++`` headers."""
    paths: list[str] = []
    for line in str(patch or "").splitlines():
        if line.startswith("+++ "):
            raw = line[4:].strip().split("\t")[0]
            if raw in ("/dev/null", ""):
                continue
            if raw.startswith("b/"):
                raw = raw[2:]
            paths.append(raw)
    return paths


def patch_problems(patch: str) -> list[str]:
    """Reasons this patch must not be attempted at all. Empty means fine."""
    problems: list[str] = []
    if not patch or not patch.strip():
        return ["empty patch"]
    if len(patch.encode("utf-8")) > MAX_PATCH_BYTES:
        problems.append(f"patch larger than {MAX_PATCH_BYTES} bytes")
    paths = touched_paths(patch)
    if not paths:
        problems.append("patch names no files")
    if len(paths) > MAX_FILES:
        problems.append(f"patch touches {len(paths)} files, limit is {MAX_FILES}")
    for path in paths:
        normalised = path.replace("\\", "/")
        if normalised.startswith("/") or ".." in Path(normalised).parts:
            problems.append(f"path escapes the repo: {path}")
        elif normalised.startswith(_FORBIDDEN_PREFIXES):
            problems.append(f"fallback may not modify CI or git internals: {path}")
        elif _FORBIDDEN_NAMES.search(normalised):
            problems.append(f"fallback may not modify credentials: {path}")
    return problems


def context_files(instruction: str, repo_root: str | Path) -> dict[str, str]:
    """Contents of the repo files the instruction names.

    The list of candidates comes from a walk of the repository, never from the
    instruction itself: the instruction only *selects* among real paths. A path
    read straight out of user text is a path-injection sink, and an owner order
    is user text however much we trust the owner.
    """
    root = Path(repo_root)
    text = str(instruction or "")
    found: dict[str, str] = {}
    for rel in _repo_index(root):
        if rel not in text and Path(rel).name not in text:
            continue
        path = root / rel
        if not _inside(root, path):
            continue
        try:
            found[rel] = path.read_text(encoding="utf-8", errors="replace")[:MAX_CONTEXT_CHARS]
        except OSError:
            continue
        if len(found) >= MAX_CONTEXT_FILES:
            break
    return found


def _inside(root: Path, path: Path) -> bool:
    """True when ``path`` really resolves inside ``root`` (symlinks included)."""
    try:
        real_root = os.path.realpath(root)
        real_path = os.path.realpath(path)
    except OSError:
        return False
    return real_path == real_root or real_path.startswith(real_root + os.sep)


def _repo_index(repo_root: str | Path, limit: int = 400) -> list[str]:
    root = Path(repo_root)
    paths: list[str] = []
    skip = {".git", "node_modules", ".venv", "__pycache__", "data", ".pytest_cache"}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in skip and not d.startswith("."))
        for name in sorted(filenames):
            if name.endswith((".py", ".md", ".yml", ".yaml", ".toml", ".json", ".txt")):
                rel = os.path.relpath(os.path.join(dirpath, name), root)
                paths.append(rel.replace(os.sep, "/"))
                if len(paths) >= limit:
                    return paths
    return paths


SYSTEM_PROMPT = """You are a careful engineer working in a Python repository.
The owner asked for a change. Reply with exactly one fenced ```diff block that
is a unified diff against the repository root, in `git diff` format, with
`diff --git a/path b/path` headers and `---`/`+++` lines.
Rules:
- Change as few files as possible, at most 6.
- Keep existing behaviour unless the owner asked to change it.
- Do not touch .github/workflows, .git, or any credential file.
- No prose, no explanation, no second block.
If you cannot make a safe change, reply with the single word: NONE."""


def build_messages(instruction: str, repo_root: str | Path) -> list[dict[str, str]]:
    """The prompt: the order, a file index, and the files it names."""
    files = context_files(instruction, repo_root)
    parts = [f"Owner order:\n{instruction}", "\nRepository files (partial index):"]
    parts.append("\n".join(_repo_index(repo_root)))
    if files:
        parts.append("\nFiles named by the order:")
        for path, text in files.items():
            parts.append(f"\n--- {path} ---\n{text}")
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": "\n".join(parts)},
    ]


def _default_call(messages: list[dict[str, str]]) -> tuple[str, str]:
    """Ask the repo's provider chain. Returns (text, provider)."""
    from genesis_protocol.ai.provider_chain import get_provider_chain

    chain = get_provider_chain()
    available = [name for name in chain.get_available_providers() if name]
    if not available:
        raise LocalAgentUnavailable("no LLM provider is configured")

    async def _ask():
        return await chain.call(messages, max_tokens=4000, temperature=0.2)

    result = asyncio.run(_ask())
    if not result.success or result.response is None:
        raise LocalAgentUnavailable(f"provider call failed: {result.error or 'no response'}")
    return result.response.content or "", result.provider_used or available[0]


def propose_patch(
    instruction: str,
    repo_root: str | Path = ".",
    call=None,
) -> PatchDraft | None:
    """Ask a provider for a patch for this order.

    Returns None when the model declined or its answer carried no diff, and
    raises ``LocalAgentUnavailable`` when there is no provider to ask. Unsafe
    patches raise ``ValueError`` so a caller cannot land one by accident.
    """
    messages = build_messages(instruction, repo_root)
    text, provider = (call or _default_call)(messages)
    patch = extract_patch(text)
    if patch is None:
        return None
    problems = patch_problems(patch)
    if problems:
        raise ValueError("; ".join(problems))
    return PatchDraft(patch=patch, provider=provider, notes=f"{len(touched_paths(patch))} file(s)")

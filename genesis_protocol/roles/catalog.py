"""The seven specialist roles and what each is allowed to touch.

A role is a *binding*, not an engine. It names an existing subsystem, the tools
the role may use, and the work it accepts. Nothing here reasons, plans or
executes: ``service.RoleCatalog`` reports it and ``router`` picks one, and the
canonical ``AgentPolicy`` still decides whether any tool actually runs.

``display_name`` is an owner-facing label. The identifier is ``role_id``, and
that is what code, manifests and grants use, so a label can change without
touching a permission.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Tuple


@dataclass(frozen=True)
class Role:
    """One specialist: a name, a subsystem to compose, and a ceiling."""

    role_id: str
    display_name: str
    title: str
    purpose: str
    backs: Tuple[str, ...]
    tools: Tuple[str, ...]
    never: Tuple[str, ...]
    accepts: Tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> Dict[str, object]:
        return {
            "role_id": self.role_id,
            "display_name": self.display_name,
            "title": self.title,
            "purpose": self.purpose,
            "backs": list(self.backs),
            "tools": list(self.tools),
            "never": list(self.never),
            "accepts": list(self.accepts),
        }


# Tools that no role may be granted. Each one runs a binary, writes to the real
# tree, reaches the network with a credential, or shells out; a specialist role
# is a reader and a reporter, so it asks the owner instead.
FORBIDDEN_ROLE_TOOLS = frozenset(
    {
        "api",
        "aws",
        "az",
        "browser",
        "crontab",
        "docker",
        "file_write",
        "gcloud",
        "gh",
        "git",
        "http",
        "kubectl",
        "pandoc",
        "pdflatex",
        "python",
        "subprocess",
        "terraform",
    }
)

ROLES: Tuple[Role, ...] = (
    Role(
        role_id="research",
        display_name="Echidna",
        title="Research and discovery",
        purpose="Find information, rank it by source quality, and say what is still unknown.",
        backs=("genesis_protocol.research", "genesis_protocol.integrations.key_free_search"),
        tools=("web_search", "tavily", "memory_search", "notes", "history_search"),
        never=(
            "presents an unverified claim as verified",
            "invents a headline, a number or a link",
        ),
        accepts=("search", "news", "research", "lookup", "khabar"),
    ),
    Role(
        role_id="security",
        display_name="Satella",
        title="Security and protection",
        purpose="Watch for threats, classify them, and recommend a response to the owner.",
        backs=("genesis_protocol.guardian.guardian",),
        tools=("memory_search", "history_search", "grep", "file_read"),
        never=(
            "deletes an account or data",
            "rotates a credential",
            "changes a permission, a setting or its own authority",
            "takes a defensive action without owner approval",
        ),
        accepts=("security", "secure", "safe", "threat", "audit", "intrusion", "suraksha"),
    ),
    Role(
        role_id="recovery",
        display_name="Minerva",
        title="Recovery and repair",
        purpose="Verify backups, run restore drills, and salvage a damaged database.",
        backs=("genesis_protocol.recovery.manager", "genesis_protocol.survival"),
        tools=("file_read", "grep", "json"),
        never=(
            "overwrites a live file without being told to",
            "restores a backup that does not re-hash to its manifest",
        ),
        accepts=("backup", "restore", "recover", "repair"),
    ),
    Role(
        role_id="data",
        display_name="Daphne",
        title="Data analysis",
        purpose="Summarise data, compute over it, and name the pattern it found.",
        backs=("genesis_protocol.agentic.sandbox", "genesis_protocol.agentic.memory"),
        tools=("pandas", "calculator", "json", "file_read"),
        never=(
            "runs code outside the bounded sandbox",
            "reports a pattern the data does not show",
        ),
        accepts=("analyse", "analyze", "dataset", "pattern", "statistics"),
    ),
    Role(
        role_id="verify",
        display_name="Typhon",
        title="Independent verification",
        purpose="Check a claim or a patch against evidence, and refuse what cannot be shown.",
        backs=(
            "genesis_protocol.evolution.adversarial",
            "genesis_protocol.investigation.verification",
        ),
        tools=("grep", "file_read", "json", "calculator"),
        never=(
            "accepts a test that passes before and after the change",
            "marks work verified on its own authority",
        ),
        accepts=("verify", "check", "review", "prove"),
    ),
    Role(
        role_id="interface",
        display_name="Carmilla",
        title="Human interface",
        purpose="Speak to the owner in plain Hinglish, keep context, and route the rest.",
        backs=("genesis_protocol.ai.identity_router", "genesis_protocol.gluten.identity"),
        tools=("memory_search", "notes", "task_manager", "web_search"),
        never=(
            "answers for another role as if it had run",
            "invents a handle, a URL, a model name or a status",
        ),
        accepts=("chat", "hello", "hi", "namaste", "explain", "remember", "status"),
    ),
    Role(
        role_id="optimize",
        display_name="Sekhmet",
        title="Efficiency",
        purpose="Hold cost, tokens, rate and time inside a budget, and refuse what would overrun.",
        backs=("genesis_protocol.bounded.autonomy", "genesis_protocol.bounded.governor"),
        tools=("calculator", "json", "history_search"),
        never=(
            "raises or removes a limit",
            "spends past a budget to finish a task",
        ),
        accepts=("optimize", "cost", "budget", "tokens", "kharcha"),
    ),
    Role(
        role_id="simulate",
        display_name="Pandora",
        title="Scenario simulation",
        purpose="Run a scenario in the sandbox and compare outcomes, and call it a simulation.",
        backs=("genesis_protocol.evolution.experiment", "genesis_protocol.agentic.sandbox"),
        tools=("calculator", "json"),
        never=(
            "claims a simulated outcome is what really happened",
            "touches the live tree or a real account",
            "predicts an event and presents the prediction as fact",
        ),
        accepts=("simulate", "simulation", "scenario", "what if", "predict"),
    ),
)

_BY_ID: Dict[str, Role] = {role.role_id: role for role in ROLES}


def role_ids() -> List[str]:
    return [role.role_id for role in ROLES]


def get_role(role_id: str) -> Role:
    role = _BY_ID.get((role_id or "").strip())
    if role is None:
        raise KeyError(f"unknown role '{role_id}'")
    return role


def unknown_grants(known_tool_names) -> Dict[str, List[str]]:
    """Role grants that name a tool the canonical registry does not define."""
    known = set(known_tool_names)
    out: Dict[str, List[str]] = {}
    for role in ROLES:
        missing = sorted(set(role.tools) - known)
        if missing:
            out[role.role_id] = missing
    return out


def forbidden_grants() -> Dict[str, List[str]]:
    """Role grants that name a tool no role is allowed to hold."""
    out: Dict[str, List[str]] = {}
    for role in ROLES:
        bad = sorted(set(role.tools) & FORBIDDEN_ROLE_TOOLS)
        if bad:
            out[role.role_id] = bad
    return out

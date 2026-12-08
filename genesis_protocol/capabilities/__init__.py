"""The capability registry: one honest list of everything Genesis can do.

Three sources already exist and are each correct on their own: the skill
registry, the tool registry and the Flask route table. Nothing here replaces
them - this package *projects* them into one shape so a caller can ask "what
can this system do, and which of it actually works here?" and get a truthful
answer.
"""

from .registry import (
    AGENT,
    EXPERIMENTAL,
    OWNER,
    PUBLIC,
    RESTRICTED,
    UNAVAILABLE,
    USER,
    WORKING,
    Capability,
    CapabilityKind,
    CapabilityRegistry,
    build_registry,
)

__all__ = [
    "AGENT",
    "EXPERIMENTAL",
    "OWNER",
    "PUBLIC",
    "RESTRICTED",
    "UNAVAILABLE",
    "USER",
    "WORKING",
    "Capability",
    "CapabilityKind",
    "CapabilityRegistry",
    "build_registry",
]

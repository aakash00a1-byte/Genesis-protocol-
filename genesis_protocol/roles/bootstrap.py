"""Seed the GLUTEN root and its seven roles on boot, if the owner asked for it.

A Space container has no durable disk, so an identity written today is gone
after the next rebuild. Seeding therefore runs at startup and is idempotent.

It is gated by one environment variable, ``GLUTEN_ROLES_ENABLED``: the owner
sets it once as a Space secret, and that setting *is* the approval. Unset means
nothing happens (fail closed), exactly as before this module existed.
"""
from __future__ import annotations

import os

_TRUTHY = {"1", "true", "yes", "on"}


def roles_enabled() -> bool:
    return (os.environ.get("GLUTEN_ROLES_ENABLED") or "").strip().lower() in _TRUTHY


def maybe_seed_roles() -> dict:
    """Register the role tree when enabled. Never raises, never blocks boot."""
    if not roles_enabled():
        return {"enabled": False, "seeded": False}
    try:
        from genesis_protocol.roles import get_role_catalog

        owner_id = os.environ.get("GLUTEN_OWNER_IDS", "").split(",")[0].strip()
        result = get_role_catalog().seed_tree(
            owner_approved=True,
            owner_id=int(owner_id) if owner_id.isdigit() else None,
        )
        print(f"roles seeded: root={result['root']} created={result['count']}")
        return {"enabled": True, "seeded": True, **result}
    except Exception as exc:  # a seeding problem must not stop the app booting
        print(f"roles seeding skipped: {type(exc).__name__}: {exc}")
        return {"enabled": True, "seeded": False, "error": f"{type(exc).__name__}: {exc}"}

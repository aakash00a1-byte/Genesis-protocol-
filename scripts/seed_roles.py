#!/usr/bin/env python3
"""Register the seven specialist roles as agent identities (owner action).

A role is inert until an owner registers it: this script is that owner action,
and it is the only way the roles enter the identity registry. Re-running is
safe - a role that already has an identity is skipped, never re-granted.

    python3 scripts/seed_roles.py --owner-approved [--owner-id 1]
    python3 scripts/seed_roles.py --owner-approved --flat [--parent agt_...]

The default registers GLUTEN as the root and the seven roles beneath it, so
every child grant is a subset of the root's. ``--flat`` registers the seven as
top-level agents (no tree), which is what the earlier slice did.

Nothing here widens a grant: each role's tool list comes from
``genesis_protocol/roles/catalog.py`` and is validated against the canonical
tool registry before anything is written.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from genesis_protocol.roles import get_role_catalog  # noqa: E402
from genesis_protocol.roles.service import RoleError  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Register the specialist roles")
    parser.add_argument(
        "--owner-approved",
        action="store_true",
        help="confirm the owner asked for this (registration is refused without it)",
    )
    parser.add_argument("--owner-id", type=int, default=None, help="owner user id")
    parser.add_argument("--parent", default=None, help="parent agent id, if any")
    parser.add_argument(
        "--flat",
        action="store_true",
        help="register the seven roles as top-level agents instead of under a GLUTEN root",
    )
    args = parser.parse_args(argv)

    catalog = get_role_catalog()
    try:
        if args.flat:
            result = catalog.seed(
                owner_approved=args.owner_approved,
                owner_id=args.owner_id,
                parent_id=args.parent,
            )
        else:
            result = catalog.seed_tree(
                owner_approved=args.owner_approved,
                owner_id=args.owner_id,
            )
    except RoleError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 1

    print(json.dumps({**result, "status": catalog.status()}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

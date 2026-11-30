#!/usr/bin/env python3
"""Report whether pull requests can merge, rule by rule. Read-only.

    python3 scripts/premerge_check.py --repo aakash00a1-byte/Genesis-protocol- --pr 91 --pr 92

Exit codes: 0 = every PR is GO or GO_VIA_SQUASH, 1 = at least one is BLOCKED,
2 = the state could not be read. It never merges, pushes or approves anything.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from genesis_protocol.security.premerge import (  # noqa: E402
    BLOCKED,
    PremergeError,
    inspect,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, help="owner/name")
    parser.add_argument("--pr", type=int, action="append", required=True,
                        help="pull request number; repeat in merge order")
    parser.add_argument("--json", action="store_true", help="machine-readable output only")
    args = parser.parse_args(argv)

    states = []
    for number in args.pr:
        try:
            states.append(inspect(args.repo, number))
        except PremergeError as exc:
            print(f"::error::PR #{number}: {exc}", file=sys.stderr)
            return 2

    if args.json:
        print(json.dumps([s.to_dict() for s in states], indent=2))
    else:
        for state in states:
            print(f"\n=== PR #{state.number}  head {state.head[:8]}  base {state.base}@{state.base_sha[:8]} ===")
            for result in state.results:
                mark = {"pass": "PASS", "pass_via_squash": "SQUASH", "fail": "FAIL",
                        "unreadable": "UNREADABLE", "not_applicable": "n/a"}[result.verdict]
                print(f"  {mark:11} {result.rule:26} {result.detail}")
            print(f"  DECISION: {state.decision}")
            for blocker in state.blockers:
                print(f"  BLOCKER : {blocker}")

    blocked = [s for s in states if s.decision == BLOCKED]
    if blocked:
        print("\nmerge order is blocked; fix the blockers above, do not bypass the rules")
        return 1
    print("\nall checked pull requests are mergeable in the given order "
          "(GO_VIA_SQUASH carries GitHub's documented caveat)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""One bounded discovery run: propose sorting networks, verify them, record it.

Runs anywhere Python 3.10+ runs - no dependencies, no network unless ``--notify``
is given. The nightly workflow calls exactly this, so a local run and a CI run
are the same code path.

    python3 scripts/discovery_run.py --width 16 --max-candidates 40

Exit code is 0 when the run completed (whatever it found) and 1 only when the
run itself broke, so a quiet night does not read as a failure.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from genesis_protocol.research.ledger import ResearchLedger  # noqa: E402
from genesis_protocol.research.search import run_campaign  # noqa: E402
from genesis_protocol.research.sorting_networks import (  # noqa: E402
    batcher,
    depth,
    proven_optimal,
    reduce_network,
    shrink,
    verify,
)


def notify(text: str) -> bool:
    """Send one Telegram message. Returns False when it could not be sent."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat = os.environ.get("TELEGRAM_ADMIN_ID")
    if not token or not chat:
        print("notify: TELEGRAM_BOT_TOKEN/TELEGRAM_ADMIN_ID unset, skipping")
        return False
    body = json.dumps({"chat_id": chat, "text": text,
                       "disable_web_page_preview": True}).encode()
    request = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage", data=body,
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status == 200
    except Exception as exc:  # delivery is best effort; the ledger is the record
        print(f"notify failed: {type(exc).__name__}: {exc}")
        return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Bounded sorting-network search")
    parser.add_argument("--width", type=int, default=16)
    parser.add_argument("--max-candidates", type=int, default=40)
    parser.add_argument("--time-budget", type=float, default=900.0)
    parser.add_argument("--ledger", default="data/research/ledger.jsonl")
    parser.add_argument("--seed", type=int, default=20261203)
    parser.add_argument("--notify", action="store_true",
                        help="message Telegram when the run beats its baseline")
    parser.add_argument("--notify-always", action="store_true",
                        help="message Telegram even when nothing improved")
    parser.add_argument("--json", action="store_true", help="print the result as JSON")
    args = parser.parse_args(argv)

    width = args.width
    if width < 2:
        print("width must be at least 2", file=sys.stderr)
        return 1

    baseline = batcher(width)
    baseline_check = verify(baseline, width)
    if not baseline_check["ok"]:
        print(f"baseline network does not verify: {baseline_check['reason']}", file=sys.stderr)
        return 1

    reduced, removed = reduce_network(baseline, width)
    shrunk = shrink(reduced, width, random.Random(args.seed))
    optimum = proven_optimal(width)

    def generator(index: int):
        """A reordered copy of the best network so far: order matters, size may not."""
        rng = random.Random(args.seed + index)
        candidate = list(shrunk)
        if len(candidate) > 2:
            start = rng.randrange(len(candidate) - 2)
            window = candidate[start:start + 3]
            rng.shuffle(window)
            candidate[start:start + 3] = window
        return candidate

    ledger = ResearchLedger(args.ledger)
    result = run_campaign(
        object_name="sorting-network",
        width=width,
        generator=generator,
        verifier=lambda net: verify(net, width),
        scorer=len,
        max_candidates=args.max_candidates,
        time_budget_s=args.time_budget,
        ledger=ledger,
        baseline_size=len(baseline),
        proven=optimum,
    )

    polished, polished_removed = (None, 0)
    if result.best is not None:
        polished, polished_removed = reduce_network(list(result.best), width)
        ledger.append(result.campaign_id, "polish", {
            "from_size": len(result.best), "to_size": len(polished),
            "removed": polished_removed, "verified": verify(polished, width)["ok"],
            "network": [list(pair) for pair in polished],
        })

    summary = {
        "campaign": result.campaign_id,
        "width": width,
        "baseline_size": len(baseline),
        "baseline_reduced_size": len(reduced),
        "shrunk_size": len(shrunk),
        "reduced_removed": removed,
        "tried": result.tried,
        "verified": result.verified,
        "rejected": result.rejected,
        "best_size": result.best_size,
        "polished_size": len(polished) if polished else None,
        "polished_removed": polished_removed,
        "polished_depth": depth(polished, width) if polished else None,
        "proven_optimal": optimum,
        "matches_proven_optimal": bool(polished and optimum is not None
                                       and len(polished) == optimum),
        "stopped_because": result.stopped_because,
        "ledger_entries": result.ledger_entries,
        "ledger_ok": result.ledger_ok,
        "verdict": result.verdict(),
    }
    if polished:
        summary["network"] = [list(pair) for pair in polished]

    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        print(f"campaign {summary['campaign']} | width {width}")
        print(f"baseline {len(baseline)} -> reduced {len(reduced)} (removed {removed}) "
              f"-> shrunk {len(shrunk)}")
        print(f"tried {result.tried} | verified {result.verified} | rejected {result.rejected}")
        print(f"best {result.best_size} -> polished {summary['polished_size']} "
              f"(proven optimum {optimum})")
        print(f"ledger {result.ledger_entries} entries, chain ok: {result.ledger_ok}")
        print(result.verdict())

    worth_a_message = summary["matches_proven_optimal"] or result.improved_on_baseline \
        or len(shrunk) < len(baseline)
    if args.notify and (worth_a_message or args.notify_always):
        message = (
            f"Discovery run (sorting networks, width {width})\n"
            f"tried {result.tried}, verified {result.verified}\n"
            f"baseline {len(baseline)} -> {summary['polished_size']} "
            f"(proven optimum {optimum})\n"
            f"{result.verdict()}"
        )
        notify(message)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

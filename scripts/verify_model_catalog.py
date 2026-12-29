#!/usr/bin/env python3
"""Compare the routing catalog against the vendors' own model lists.

The catalog in ``scoring_engine.py`` is a copy of numbers that live somewhere
else, so it drifts silently: a retired model keeps being routed to, a context
window stops matching, a price triples. Nothing in a unit test can catch that,
because the truth is on the other side of the network.

Two sources are used, both reachable without a paid key:

  * Google's ``v1beta/models`` endpoint - needs ``GEMINI_API_KEY``. It is the
    vendor speaking, so it wins for Gemini.
  * OpenRouter's public ``/api/v1/models`` list - no key at all. It is an
    aggregator, so it is only used for Anthropic and OpenAI, whose own APIs
    need credentials this script does not assume.

Usage:
    python3 scripts/verify_model_catalog.py            # report drift
    python3 scripts/verify_model_catalog.py --json     # machine readable
    python3 scripts/verify_model_catalog.py --strict   # retirements fail too

Exit code is 0 when the catalog matches, 1 when it drifted, 2 when no source
could be reached (which is not the same thing as "the catalog is wrong").
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.request
from pathlib import Path
from typing import Dict, Iterable, List, Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from genesis_protocol.ai.scoring_engine import ScoringEngine  # noqa: E402

OPENROUTER_MODELS = "https://openrouter.ai/api/v1/models"
GOOGLE_MODELS = "https://generativelanguage.googleapis.com/v1beta/models"
# The catalog stores Anthropic and OpenAI ids bare; OpenRouter prefixes them.
FAMILY_PREFIX = {"claude": "anthropic/", "openai": "openai/", "gemini": "google/"}


def fetch_json(url: str, timeout: float = 20.0) -> dict:
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - fixed URLs
        return json.loads(resp.read().decode("utf-8"))


def google_facts(payload: dict) -> Dict[str, dict]:
    """Model name -> {context_window, max_tokens} from Google's own endpoint."""
    out: Dict[str, dict] = {}
    for model in payload.get("models", []):
        name = str(model.get("name", "")).replace("models/", "")
        if not name:
            continue
        out[name] = {
            "context_window": model.get("inputTokenLimit"),
            "max_tokens": model.get("outputTokenLimit"),
            "source": "google",
        }
    return out


def openrouter_facts(payload: dict) -> Dict[str, dict]:
    """Bare model id -> {context_window, max_tokens, pricing} from OpenRouter."""
    out: Dict[str, dict] = {}
    for model in payload.get("data", []):
        ident = str(model.get("id", ""))
        if not ident:
            continue
        pricing = model.get("pricing") or {}
        entry = {
            "context_window": model.get("context_length"),
            "source": "openrouter",
        }
        try:
            entry["pricing_usd_per_mtok"] = {
                "input": round(float(pricing.get("prompt", 0)) * 1_000_000, 4),
                "output": round(float(pricing.get("completion", 0)) * 1_000_000, 4),
            }
        except (TypeError, ValueError):
            pass
        out[ident.lower()] = entry
    return out


def normalize(ident: str) -> str:
    """One spelling per model, whatever the source called it.

    Vendors disagree with each other and with themselves: ``claude-sonnet-4.5``
    on OpenRouter, ``claude-sonnet-4-5-20250929`` from Anthropic,
    ``anthropic/claude-sonnet-4-5`` in the catalog. Dots, vendor prefixes and
    date stamps are all noise for the purpose of comparing facts.
    """
    bare = str(ident).strip().lower().rsplit("/", 1)[-1]
    bare = re.sub(r"-\d{8}$", "", bare)
    bare = re.sub(r"-\d{4}-\d{2}-\d{2}$", "", bare)
    return bare.replace(".", "-")


def compare(catalog: Dict[str, dict], live: Dict[str, dict],
            providers: Iterable[str] = ("claude", "openai", "gemini")) -> List[dict]:
    """Return one finding per disagreement between the catalog and live data.

    ``live`` is keyed by the id each source reports, with or without a vendor
    prefix; a model the source does not list is reported as retired rather than
    silently skipped, because a retired model is exactly what this looks for.
    """
    index = {normalize(ident): entry for ident, entry in live.items()}
    findings: List[dict] = []
    wanted = set(providers)
    for name, entry in sorted(catalog.items()):
        if entry.get("provider") not in wanted:
            continue
        live_entry = index.get(normalize(name))
        if live_entry is None:
            findings.append({"model": name, "kind": "retired", "field": "listed"})
            continue
        for field in ("context_window", "max_tokens", "pricing_usd_per_mtok"):
            if field not in entry or live_entry.get(field) is None:
                continue
            # OpenRouter's max_completion_tokens depends on which upstream route
            # answers, so it disagrees with itself between calls. Only a vendor
            # speaking about its own model is allowed to correct that field.
            if field == "max_tokens" and live_entry.get("source") != "google":
                continue
            if entry[field] != live_entry[field]:
                findings.append({"model": name, "kind": "value", "field": field,
                                 "catalog": entry[field], "live": live_entry[field]})
    return findings


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="machine readable output")
    parser.add_argument("--strict", action="store_true",
                        help="also fail when a model is no longer listed by the vendor")
    args = parser.parse_args(argv)

    live: Dict[str, dict] = {}
    sources = []

    key = (os.environ.get("GEMINI_API_KEY") or "").strip()
    if key:
        try:
            live.update(google_facts(fetch_json(f"{GOOGLE_MODELS}?key={key}&pageSize=200")))
            sources.append("google")
        except Exception as exc:  # noqa: BLE001 - a source being down is reported
            print(f"warn: Google models unreachable: {exc}", file=sys.stderr)
    try:
        live.update(openrouter_facts(fetch_json(OPENROUTER_MODELS)))
        sources.append("openrouter")
    except Exception as exc:  # noqa: BLE001
        print(f"warn: OpenRouter models unreachable: {exc}", file=sys.stderr)

    if not sources:
        print("no model source reachable; the catalog was not checked", file=sys.stderr)
        return 2

    findings = compare(ScoringEngine.MODEL_CATALOG, live)
    wrong = [f for f in findings if f["kind"] == "value"]
    retired = [f for f in findings if f["kind"] == "retired"]

    if args.json:
        print(json.dumps({"sources": sources, "findings": findings}, indent=2))
    elif findings:
        print(f"catalog checked against {', '.join(sources)}: "
              f"{len(wrong)} wrong value(s), {len(retired)} retired model(s)")
        for f in wrong:
            print(f"  WRONG  {f['model']}: {f['field']} catalog={f['catalog']} live={f['live']}")
        for f in retired:
            print(f"  RETIRED {f['model']}: the vendor no longer lists it")
    else:
        print(f"catalog matches live data (sources: {', '.join(sources)})")

    # A wrong number corrupts routing silently; a retired entry only matters if
    # something still calls it, so it warns unless --strict asks otherwise.
    return 1 if wrong or (args.strict and retired) else 0


if __name__ == "__main__":
    raise SystemExit(main())

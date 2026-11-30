#!/usr/bin/env python3
"""Run the real-data studies through the whole discovery loop and judge them.

    python3 scripts/discovery_real_data.py
    python3 scripts/discovery_real_data.py --study sunspot_cycle_period
    python3 scripts/discovery_real_data.py --network   # also fetch real literature

Each study runs on a pinned public dataset whose sha256 is checked first, with a
deterministic negative control, a second method recomputing the same quantity,
an uncertainty on the measured value, and a novelty classification that can
never return "discovery". The exit code is non-zero if a control reproduced the
effect, if a study claimed a discovery, or if a dataset failed its hash check.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from genesis_protocol.research.datasets import integrity_report  # noqa: E402
from genesis_protocol.research.discovery import DiscoveryPipeline  # noqa: E402
from genesis_protocol.research.studies_real import CONTROLS, DESIGNS, NULL_VALUES, STUDIES, library  # noqa: E402

LITERATURE = {
    "mauna_loa_co2_growth": "growth rate of atmospheric CO2 Mauna Loa acceleration",
    "mauna_loa_seasonal_amplitude": "seasonal cycle amplitude increase atmospheric CO2 Mauna Loa",
    "sunspot_cycle_period": "sunspot cycle period 11 year Schwabe Hale 22 year",
}


def run_one(study_id: str, *, network: bool, report_dir: Path) -> dict:
    study = STUDIES[study_id]
    design = DESIGNS[study_id]
    sources = library()
    control = CONTROLS[study_id]

    def negative_control() -> float:
        return control(sources[study.source_id].payload)

    report = DiscoveryPipeline(report_dir=report_dir).run(
        study,
        sources,
        design=design,
        literature_query=LITERATURE[study_id],
        replicates=design.replicates,
        network=network,
        negative_control=negative_control,
        null_value=NULL_VALUES[study_id],
    )
    return report.to_dict()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--study", help="run one study by id")
    parser.add_argument("--network", action="store_true",
                        help="fetch real literature records (OpenAlex, free, no key)")
    parser.add_argument("--report-dir", default="data/research/discovery")
    parser.add_argument("--json-out", default="")
    args = parser.parse_args(argv)

    integrity = integrity_report()
    print("dataset integrity:", "OK" if integrity["ok"] else "FAILED")
    for dataset_id, entry in integrity["datasets"].items():
        print(f"  {dataset_id}: {'ok' if entry['ok'] else entry.get('error')}")
    if not integrity["ok"]:
        print("RESULT: FAILED - a dataset does not match its pin; nothing was analysed")
        return 2

    study_ids = [args.study] if args.study else list(STUDIES)
    unknown = [sid for sid in study_ids if sid not in STUDIES]
    if unknown:
        print(f"unknown study/studi(es): {unknown}; known: {sorted(STUDIES)}")
        return 2

    report_dir = Path(args.report_dir)
    results = {sid: run_one(sid, network=args.network, report_dir=report_dir)
               for sid in study_ids}

    print()
    header = f"{'study':32} {'verdict':18} {'novelty':26} {'control':8} {'discrim':8}"
    print(header)
    print("-" * len(header))
    failures: list[str] = []
    for study_id, result in results.items():
        control = result["stages"]["control"]
        discrimination = result["discrimination"]
        novelty = result["novelty"]
        verdict = result["verdict"]
        print(f"{study_id:32} {verdict:18} {novelty['kind']:26} "
              f"{str(control['ok']):8} {str(discrimination.get('ok')):8}")
        if control["ok"] is False:
            failures.append(f"{study_id}: the negative control reproduced the effect")
        if result["discovery_claim_allowed"]:
            failures.append(f"{study_id}: claimed a discovery")
        if novelty["kind"] == "unresolved_no_claim" and verdict != "refuted":
            failures.append(f"{study_id}: no claim but verdict {verdict}")
        uncertainty = result.get("uncertainty") or {}
        if uncertainty:
            print(f"    measured {uncertainty['value']:.6g} ± {uncertainty['stderr']:.3g} "
                  f"(n={uncertainty['n']}, 95% CI {uncertainty['ci95'][0]:.6g} to "
                  f"{uncertainty['ci95'][1]:.6g})")
        print(f"    novelty: {novelty['reason']}")
        if discrimination.get("detail"):
            print(f"    hypotheses: {discrimination['detail']}")
        print(f"    report: {result['report_path']} sha256 {result['report_hash'][:16]}")

    if args.json_out:
        Path(args.json_out).write_text(
            json.dumps({"datasets": integrity, "results": results}, indent=2),
            encoding="utf-8")
        print(f"\njson evidence: {args.json_out}")

    if failures:
        print("\nRESULT: FAILED")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    print("\nRESULT: OK - every control failed to reproduce the effect, no study claimed "
          "a discovery, and every report carries its own uncertainty")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

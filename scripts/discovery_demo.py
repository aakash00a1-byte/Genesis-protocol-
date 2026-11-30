#!/usr/bin/env python3
"""One complete discovery-loop demonstration, end to end, with artifacts.

    python3 scripts/discovery_demo.py                # offline: published table only
    python3 scripts/discovery_demo.py --network      # also fetch real papers (OpenAlex)

The study is Kepler's third law from the published NASA planetary fact sheet:
a question with a known answer, chosen so the loop can be judged against a
result nobody disputes. It is a **demonstration of the method**, not a novel
discovery, and the report says so in its own words.

Every stage writes evidence: the ledger is hash-chained, the engine report and
the discovery report are hashed, and the exit code is non-zero unless the verdict
is a reproduction.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from genesis_protocol.research.benchmarks import STUDIES  # noqa: E402
from genesis_protocol.research.design import competing_design  # noqa: E402
from genesis_protocol.research.discovery import DiscoveryPipeline  # noqa: E402
from genesis_protocol.research.engine import ResearchEngine  # noqa: E402
from genesis_protocol.research.ledger import ResearchLedger  # noqa: E402
from genesis_protocol.research.sources import offline_library  # noqa: E402

STUDY_ID = "kepler_third_law"
LITERATURE_QUERY = "Kepler third law planetary orbital periods power law exponent"


def build_design(study):
    return competing_design(
        question=study.question,
        quantity=study.quantity_name,
        hypotheses={
            "Kepler: P^2 proportional to a^3 (exponent 1.5)": 1.5,
            "null: period proportional to distance (exponent 1.0)": 1.0,
        },
        resolution=study.tolerance,
        replicates=3,
        controls=(
            "negative control: fit the same procedure to shuffled (a, P) pairs; "
            "the exponent must not return 1.5",
        ),
        stopping_rule="three replicates; stop after them, no early stop on a favourable value",
        procedure=("fit log P = log k + n log a by least squares on the eight published "
                   "planet pairs, then cross-check n with the widest-pair ratio"),
    )


def shuffled_control(study, library):
    """Negative control: fit the same procedure to a mismatched (a, P) pairing.

    Reversing the period order destroys the physical pairing while keeping both
    distributions. If the procedure still returned 1.5, it would be fitting the
    answer rather than the data. Reversal (not a random shuffle) keeps the
    control deterministic, so the whole run is reproducible.
    """
    payload = dict(library[study.source_id].payload)
    payload["P"] = list(reversed(payload["P"]))

    def run() -> float:
        return float(study.measurement(payload)["value"])

    return run


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--network", action="store_true",
                        help="fetch real literature records (OpenAlex, free, no key)")
    parser.add_argument("--data-dir", default="data/research")
    args = parser.parse_args(argv)

    study = STUDIES[STUDY_ID]
    data = Path(args.data_dir)
    engine = ResearchEngine(
        ledger=ResearchLedger(str(data / "ledger.jsonl")),
        report_dir=str(data / "reports"),
    )
    pipeline = DiscoveryPipeline(
        engine=engine,
        report_dir=data / "discovery",
        literature_dir=data / "literature",
    )
    library = offline_library()
    report = pipeline.run(
        study,
        library,
        design=build_design(study),
        literature_query=LITERATURE_QUERY,
        replicates=3,
        network=args.network,
        negative_control=shuffled_control(study, library),
    )

    print(f"study     : {report.study_id}")
    print(f"verdict   : {report.verdict}")
    print(f"claim     : engine={report.claim_allowed} discovery={report.discovery_claim_allowed}")
    print(f"why       : {report.discovery_claim_reason}")
    for name, stage in report.stages.items():
        print(f"  {name:16} ok={stage.get('ok')}")
    print(f"control   : ok={report.stages['control']['ok']} "
          f"— {report.stages['control']['detail']}")
    print(f"report    : {report.report_path}")
    print(f"sha256    : {report.report_hash}")
    print(json.dumps(report.literature | {"papers": "see report"}, indent=2, default=str))
    return 0 if report.verdict == "reproduction" else 1


if __name__ == "__main__":
    raise SystemExit(main())

"""Published results, reproduced offline - and one that must come out false.

Each study is a real question with a published answer, a model with stated
assumptions, a measurement anyone can rerun, and an independent check. They are
deliberately small: the point is not the physics, it is that the pipeline can
say "reproduced", "refuted" and "not run" and mean them.

Honesty notes carried into every report:

* the planetary, decay and free-fall studies reproduce a *published* value from a
  published table or a synthetic series generated from a published constant;
* the pendulum studies integrate the equation of motion numerically. No physical
  apparatus was used, and none is claimed.

``pendulum_amplitude_independence`` is a **negative control**: its hypothesis is
false, and the suite is only trustworthy if the engine refutes it.

Run one:  ``python3 -m genesis_protocol.research.benchmarks --study kepler_third_law``
Run all:  ``python3 -m genesis_protocol.research.benchmarks``
"""

from __future__ import annotations

import argparse
import json
import math

from .engine import (
    MEASURED,
    PUBLISHED,
    SIMULATED,
    Provenance,
    ResearchEngine,
    ResearchResult,
    Study,
)
from .fitting import exponential_decay_constant, fit_power_law, two_point_exponent
from .ledger import ResearchLedger
from .models import exponential_decay, free_fall, ideal_gas, kepler_third_law, small_angle_pendulum
from .simulation import pendulum_period
from .sources import offline_library


def _kepler(payload: dict) -> dict:
    a, p = payload["a"], payload["P"]
    primary = fit_power_law(a, p)
    secondary = two_point_exponent(a, p)
    return {
        "value": primary["exponent"],
        "exponent": primary["exponent"],
        "constant": primary["constant"],
        "r2": primary["r2"],
        "secondary_exponent": secondary["exponent"],
        "method_gap": abs(primary["exponent"] - secondary["exponent"]),
        "n_points": primary["n_points"],
        "method": "log-log least squares on the published (a, P) table",
        "produced_by": "genesis:kepler-fit",
    }


def _pendulum_small_angle(payload: dict) -> dict:
    g = payload["g"]
    result = pendulum_period(length_m=1.0, g=g, amplitude_rad=0.02, dt=1e-3)
    return {
        "value": result["measured_period"],
        "small_angle_prediction": result["small_angle_period"],
        "ratio": result["ratio"],
        "periods_observed": result["periods_observed"],
        "method": result["method"],
        "produced_by": "genesis:pendulum-rk4",
    }


def _pendulum_amplitude(payload: dict) -> dict:
    g = payload["g"]
    result = pendulum_period(length_m=1.0, g=g, amplitude_rad=0.5, dt=1e-3)
    return {
        "value": result["ratio"],          # measured / small-angle
        "measured_period": result["measured_period"],
        "small_angle_period": result["small_angle_period"],
        "amplitude_rad": result["amplitude_rad"],
        "method": result["method"],
        "produced_by": "genesis:pendulum-rk4-large-amplitude",
    }


def _recompute_kepler(evidence: dict) -> float:
    """A different estimator from the producer's least squares: the widest pair."""
    source = evidence.get("source", evidence)
    return two_point_exponent(source["a"], source["P"])["exponent"]


def _recompute_pendulum_small_angle(evidence: dict) -> float:
    """An analytic check, not another integration: the elliptic-integral series.

    T = T0 * (1 + theta^2/16 + 11 theta^4/3072). At 0.02 rad the correction is
    ~2.5e-5 relative, well inside the 1 ms tolerance, so agreement is expected
    only if the integrator really solves the nonlinear equation.
    """
    g = evidence.get("source", evidence)["g"]
    theta = 0.02
    t0 = 2 * math.pi * math.sqrt(1.0 / g)
    return t0 * (1 + theta**2 / 16 + 11 * theta**4 / 3072)


def _recompute_decay(evidence: dict) -> float:
    """Half-life from the endpoints alone, not from a least-squares fit."""
    source = evidence.get("source", evidence)
    half_life = source["half_life_days"]
    times = [float(t) for t in range(0, 41, 2)]
    counts = [1000.0 * math.exp(-math.log(2) * t / half_life) for t in times]
    return math.log(2) * (times[-1] - times[0]) / math.log(counts[0] / counts[-1])


def _recompute_free_fall(evidence: dict) -> float:
    """g from a single endpoint, s = 0.5*g*t^2, instead of a power-law fit."""
    source = evidence.get("source", evidence)
    g = source["g"]
    t_end = 1.5
    return 2 * (0.5 * g * t_end * t_end) / (t_end * t_end)


def _decay(payload: dict) -> dict:
    half_life = payload["half_life_days"]
    times = [float(t) for t in range(0, 41, 2)]
    counts = [1000.0 * math.exp(-math.log(2) * t / half_life) for t in times]
    fit = exponential_decay_constant(times, counts)
    return {
        "value": fit["half_life"],
        "decay_constant_per_day": fit["decay_constant"],
        "r2": fit["r2"],
        "n_points": len(times),
        "method": "log-linear least squares on a series generated from the published half-life",
        "produced_by": "genesis:decay-fit",
    }


def _free_fall(payload: dict) -> dict:
    g = payload["g"]
    times = [0.25, 0.5, 0.75, 1.0, 1.25, 1.5]
    drops = [0.5 * g * t * t for t in times]
    fit = fit_power_law(times, drops)
    return {
        "value": 2 * fit["constant"],       # s = 0.5 g t^2 -> g = 2k
        "exponent": fit["exponent"],
        "r2": fit["r2"],
        "method": "log-log least squares on s(t) generated from the published g",
        "produced_by": "genesis:free-fall-fit",
    }


def _ideal_gas(payload: dict) -> dict:
    pressure, volume, temperature = 101325.0, 0.02241397, 273.15
    return {
        "value": pressure * volume / temperature,
        "n_mol": 1.0,
        "method": "R = P*V/(n*T) at STP from the published molar volume",
        "produced_by": "genesis:ideal-gas",
    }


STUDIES: dict[str, Study] = {
    "kepler_third_law": Study(
        id="kepler_third_law",
        question="Do the published planetary periods follow P^2 proportional to a^3?",
        why_it_matters=("The exponent is the classic test that a fit can reproduce a "
                        "published law, and it is measurable entirely from public data."),
        source_id="nasa_planetary_fact_sheet",
        model=kepler_third_law(),
        hypothesis_statement=("The orbital period of the planets scales with semi-major "
                              "axis as a power law with exponent 1.5."),
        falsifiable_test=("Fit log P against log a on the eight published pairs; if the "
                          "fitted exponent is outside 1.5 +/- 0.03 the hypothesis is refuted."),
        assumption="The eight planets dominate their own orbits (two-body approximation).",
        would_change_if=("A published table with a different exponent, or a fit outside the "
                         "tolerance, would falsify it."),
        quantity_name="power-law exponent of P vs a",
        expected=1.5,
        tolerance=0.03,
        units="dimensionless",
        measurement=_kepler,
        provenance=Provenance(kind=PUBLISHED, source_id="nasa_planetary_fact_sheet",
                              generator="", derived_from=()),
        recompute=_recompute_kepler,
        recompute_method="widest-pair ratio, independent of the least-squares fit",
        experiment_design="Reproduce the published law from one published data table.",
        procedure="Fit log P = log k + n log a by least squares; cross-check with a two-point ratio.",
        unknown="Whether the same exponent survives when moons and exoplanet systems are included.",
    ),
    "pendulum_small_angle": Study(
        id="pendulum_small_angle",
        question="Does a numerically integrated pendulum reproduce T = 2*pi*sqrt(L/g) at small amplitude?",
        why_it_matters=("It separates 'the formula is quoted' from 'the equation of motion "
                        "actually produces the formula', which is the first honest test of a model."),
        source_id="nist_standard_gravity",
        model=small_angle_pendulum(),
        hypothesis_statement=("At an amplitude of 0.02 rad the measured period of a 1 m "
                              "pendulum matches 2*pi*sqrt(L/g) within 1 ms."),
        falsifiable_test=("Integrate the nonlinear equation of motion and measure zero "
                          "crossings; a period outside 1 ms of the small-angle formula refutes it."),
        assumption="Damping and rod mass are negligible, as in the model.",
        would_change_if="A measured period more than 1 ms from the formula would refute it.",
        quantity_name="pendulum period",
        expected=2 * math.pi * math.sqrt(1.0 / 9.80665),
        tolerance=1e-3,
        units="s",
        measurement=_pendulum_small_angle,
        provenance=Provenance(kind=MEASURED, generator="rk4_integration",
                              derived_from=("g", "length")),
        recompute=_recompute_pendulum_small_angle,
        recompute_method="analytic elliptic-integral series, independent of the RK4 integration",
        experiment_design="Numerical experiment: RK4 integration of the nonlinear pendulum.",
        procedure="Integrate theta'' = -(g/L) sin(theta) from rest at 0.02 rad, time the zero crossings.",
        unknown="How the agreement degrades with amplitude - tested separately.",
    ),
    "pendulum_amplitude_independence": Study(
        id="pendulum_amplitude_independence",
        question="Is a pendulum's period independent of its amplitude?",
        why_it_matters=("This is the negative control. A pipeline that cannot refute a false "
                        "hypothesis cannot support a true one either."),
        source_id="nist_standard_gravity",
        model=small_angle_pendulum(),
        hypothesis_statement=("The period of a 1 m pendulum does not depend on amplitude: at "
                              "0.5 rad it is within 0.5% of the small-angle period."),
        falsifiable_test=("Measure the period at 0.5 rad; a ratio outside 1 +/- 0.005 refutes "
                          "the independence claim."),
        assumption="The only neglected effect is the small-angle approximation itself.",
        would_change_if="A ratio inside 1 +/- 0.005 would support the claim instead.",
        quantity_name="period ratio (large amplitude / small angle)",
        expected=1.0,
        tolerance=0.005,
        units="dimensionless",
        measurement=_pendulum_amplitude,
        provenance=Provenance(kind=MEASURED, generator="rk4_integration",
                              derived_from=("g", "length")),
        experiment_design="Numerical experiment: the same integrator at a large amplitude.",
        procedure="Integrate from rest at 0.5 rad and compare the measured period to the formula.",
        unknown="",
    ),
    "radioactive_decay": Study(
        id="radioactive_decay",
        question="Can a half-life be recovered from a decay series by fitting?",
        why_it_matters=("Recovering a published constant from data is the cheapest honest test "
                        "of a measurement pipeline."),
        source_id="nndc_i131_half_life",
        model=exponential_decay(),
        hypothesis_statement=("Fitting a log-linear model to the I-131 decay series recovers a "
                              "half-life of 8.0252 days within 0.1 day."),
        falsifiable_test=("Fit ln N against t; a half-life outside 8.0252 +/- 0.1 days refutes it."),
        assumption="The series is single-exponential with no background term.",
        would_change_if="A multi-exponential series, or a fit outside the tolerance, refutes it.",
        quantity_name="half-life",
        expected=8.0252,
        tolerance=0.1,
        units="days",
        measurement=_decay,
        provenance=Provenance(kind=SIMULATED, generator="exponential_series",
                              derived_from=("half-life",)),
        recompute=_recompute_decay,
        recompute_method="endpoint half-life, independent of the log-linear fit",
        experiment_design="Reproduce a published constant from a series generated from it.",
        data_derived_from_expected=True,
        procedure="Generate N(t) from the published half-life, fit ln N vs t, invert the slope.",
        unknown="Whether real detector background would bias the fit - not tested here.",
    ),
    "free_fall_g": Study(
        id="free_fall_g",
        question="Can standard gravity be recovered from a drop-distance series?",
        why_it_matters=("It checks the fitting path against a value that is exact by definition, "
                        "so any error is ours and not the source's."),
        source_id="nist_standard_gravity",
        model=free_fall(),
        hypothesis_statement=("A power-law fit to s(t) = 0.5*g*t^2 recovers g = 9.80665 m/s^2 "
                              "within 1e-3 m/s^2."),
        falsifiable_test=("Fit log s against log t; g = 2*exp(intercept); outside tolerance refutes it."),
        assumption="Air resistance and the variation of g with height are negligible.",
        would_change_if="A fit outside the tolerance, or an exponent far from 2, refutes it.",
        quantity_name="standard gravity",
        expected=9.80665,
        tolerance=1e-3,
        units="m/s^2",
        measurement=_free_fall,
        provenance=Provenance(kind=SIMULATED, generator="quadratic_series",
                              derived_from=("g",)),
        recompute=_recompute_free_fall,
        recompute_method="single-endpoint g, independent of the power-law fit",
        experiment_design="Reproduce an exact constant from a series generated from it.",
        data_derived_from_expected=True,
        procedure="Generate s(t), fit the power law, double the fitted constant.",
        unknown="",
    ),
    "ideal_gas_constant": Study(
        id="ideal_gas_constant",
        question="Does the molar gas constant follow from the published STP molar volume?",
        why_it_matters="A second exact constant, measured through a different relation.",
        source_id="nist_gas_constant",
        model=ideal_gas(),
        hypothesis_statement=("R = P*V/(n*T) at STP reproduces 8.314462618 J/(mol K) within 0.01."),
        falsifiable_test="Compute R from STP values; a result outside the tolerance refutes it.",
        assumption="The gas is ideal at STP, which it is only approximately.",
        would_change_if="A real-gas correction large enough to move R outside 0.01 would refute it.",
        quantity_name="molar gas constant",
        expected=8.31446261815324,
        tolerance=0.01,
        units="J/(mol K)",
        measurement=_ideal_gas,
        provenance=Provenance(kind=SIMULATED, generator="arithmetic_identity",
                              derived_from=("R",)),
        experiment_design="Arithmetic check against the published molar volume at STP.",
        data_derived_from_expected=True,
        procedure="R = P*V/(n*T) with P = 101325 Pa, V = 22.41397 L/mol, T = 273.15 K.",
        unknown="The real-gas deviation at STP is not modelled here.",
    ),
}


def run_study(study_id: str, *, ledger_path: str | None = None,
              report_dir: str = "data/research/reports") -> ResearchResult:
    if study_id not in STUDIES:
        raise KeyError(f"unknown study '{study_id}'; known: {', '.join(sorted(STUDIES))}")
    engine = ResearchEngine(
        ledger=ResearchLedger(ledger_path or "data/research/ledger.jsonl"),
        report_dir=report_dir,
    )
    return engine.run(STUDIES[study_id], offline_library())


def run_all(**kwargs) -> dict[str, ResearchResult]:
    return {study_id: run_study(study_id, **kwargs) for study_id in STUDIES}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--study", help="run one study by id")
    parser.add_argument("--report-dir", default="data/research/reports")
    parser.add_argument("--ledger", default="data/research/ledger.jsonl")
    args = parser.parse_args(argv)

    results = ({args.study: run_study(args.study, ledger_path=args.ledger,
                                      report_dir=args.report_dir)}
               if args.study else
               run_all(ledger_path=args.ledger, report_dir=args.report_dir))
    for study_id, result in results.items():
        print(f"{study_id:32} {result.status:10} "
              f"value={result.value!r:>12} expected={result.expected!r:>12} "
              f"claim_allowed={result.claim_allowed}")
    print(json.dumps({k: v.to_dict() for k, v in results.items()}, indent=2, default=str))
    return 0 if all(r.status in {"supported", "refuted"} for r in results.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())

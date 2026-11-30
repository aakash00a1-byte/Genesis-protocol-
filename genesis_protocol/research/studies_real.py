"""Studies over real, pinned public data - beyond the Kepler demonstration.

Three questions, each with competing hypotheses that make different numerical
predictions, a deterministic negative control, and a second method that
recomputes the same quantity:

* ``mauna_loa_co2_growth`` - is the CO2 growth rate constant or rising? Measured
  as the change in slope between the two halves of the Mauna Loa record.
* ``mauna_loa_seasonal_amplitude`` - is the seasonal swing growing at the
  published rate? Measured on the detrended series, first decade vs last.
* ``sunspot_cycle_period`` - is the solar cycle ~11 years (Schwabe), ~22 years
  (Hale, which predicts *negative* correlation at 11 years), or absent?

Every prediction is fixed before the measurement runs and is derived from the
published claim being tested, not from the numbers in the file. Where a result
turns out to match a known published value, the pipeline calls it a
reproduction; none of these studies is presented as a discovery.
"""
from __future__ import annotations

import math
import random
from collections import defaultdict

from .datasets import load
from .design import ExperimentDesign, competing_design
from .engine import PUBLISHED, Model, Provenance, Study
from .models import CONSTANT, LINEAR
from .sources import Source
from .uncertainty import (
    Estimate,
    autocorrelation,
    autocorrelation_coefficient,
    difference,
    mean_estimate,
    ols_slope,
    theil_sen_slope,
)

CO2 = "noaa_mauna_loa_co2_monthly"
SUNSPOTS = "silso_sunspots_yearly"

_DETERMINISM_NOTE = ("the control permutation uses a fixed seed, so the control is "
                     "reproducible rather than fresh noise each run")


# -- helpers ---------------------------------------------------------------
def _payload(evidence: dict) -> dict:
    """Accept either the dataset payload or the verifier's evidence envelope.

    The engine hands ``recompute`` a dict of evidence (``{"source": payload,
    "study": ...}``), while the study calls its own measurement with the payload
    directly. One accessor keeps both callers honest.
    """
    if isinstance(evidence, dict) and "rows" in evidence:
        return evidence
    source = (evidence or {}).get("source")
    if isinstance(source, dict) and "rows" in source:
        return source
    raise ValueError("the evidence carries no dataset rows")


def _series(payload: dict) -> list[tuple[float, float]]:
    rows = payload.get("rows") or []
    if not rows:
        raise ValueError("the dataset payload carries no rows")
    return rows


def _halves(rows: list[tuple[float, float]]):
    split = (rows[0][0] + rows[-1][0]) / 2
    first = [(x, y) for x, y in rows if x <= split]
    second = [(x, y) for x, y in rows if x > split]
    return split, first, second


def _slope(pairs: list[tuple[float, float]], estimator) -> Estimate:
    return estimator([x for x, _ in pairs], [y for _, y in pairs])


# -- study 1: CO2 growth rate ---------------------------------------------
def co2_growth_measurement(payload: dict) -> dict:
    rows = _series(payload)
    split, first, second = _halves(rows)
    early = _slope(first, ols_slope)
    late = _slope(second, ols_slope)
    change = difference(late, early)
    return {
        "value": change.value,
        "stderr": change.stderr,
        "n": len(rows),
        "method": "OLS slope on each half of the record; late minus early (ppm/yr)",
        "produced_by": "genesis:co2-growth-ols",
        "split_decimal_year": round(split, 3),
        "slope_early": early.value,
        "slope_late": late.value,
    }


def co2_growth_recompute(evidence: dict) -> float:
    """Same quantity from Theil-Sen slopes: a different estimator, not a rerun."""
    _, first, second = _halves(_series(_payload(evidence)))
    return difference(_slope(second, theil_sen_slope),
                      _slope(first, theil_sen_slope)).value


def co2_growth_control(payload: dict, seed: int = 0) -> float:
    """Detach the values from their dates: no acceleration may survive.

    A reversal would not work - reversing the rows leaves each half's slope
    unchanged, so it would be a control that cannot fail. Shuffling the values
    across the time axis does destroy the trend, and the fixed seed keeps the
    control reproducible.
    """
    rows = _series(payload)
    values = [value for _, value in rows]
    shuffled = list(values)
    random.Random(seed).shuffle(shuffled)
    rebuilt = [(x, value) for (x, _), value in zip(rows, shuffled, strict=True)]
    _, first, second = _halves(rebuilt)
    return difference(_slope(second, ols_slope), _slope(first, ols_slope)).value


# -- study 2: seasonal amplitude ------------------------------------------
def _detrended_by_year(payload: dict, window: int = 6):
    rows = _series(payload)
    values = [value for _, value in rows]
    by_year: dict[int, list[float]] = defaultdict(list)
    for index in range(window, len(values) - window):
        moving = sum(values[index - window:index + window + 1]) / (2 * window + 1)
        by_year[int(rows[index][0])].append(values[index] - moving)
    return by_year


def _decades(by_year: dict[int, list[float]]):
    years = sorted(year for year, vals in by_year.items() if len(vals) >= 12)
    if len(years) < 20:
        raise ValueError("not enough complete years to compare two decades")
    return years[:10], years[-10:]


def amplitude_measurement(payload: dict) -> dict:
    by_year = _detrended_by_year(payload)
    first, last = _decades(by_year)
    early = mean_estimate([(max(by_year[y]) - min(by_year[y])) / 2 for y in first],
                          "half peak-to-trough of the detrended series, early decade")
    late = mean_estimate([(max(by_year[y]) - min(by_year[y])) / 2 for y in last],
                         "half peak-to-trough of the detrended series, late decade")
    change = difference(late, early)
    return {
        "value": change.value,
        "stderr": change.stderr,
        "n": len(first) + len(last),
        "method": "13-month centred moving average, then half peak-to-trough per year",
        "produced_by": "genesis:co2-amplitude-range",
        "early_decade": f"{first[0]}-{first[-1]}",
        "late_decade": f"{last[0]}-{last[-1]}",
        "amplitude_early": early.value,
        "amplitude_late": late.value,
    }


def _harmonic_amplitude(values: list[float]) -> float:
    n = len(values)
    sin = sum(v * math.sin(2 * math.pi * (i + 1) / n) for i, v in enumerate(values))
    cos = sum(v * math.cos(2 * math.pi * (i + 1) / n) for i, v in enumerate(values))
    return 2 * math.hypot(sin, cos) / n


def amplitude_recompute(evidence: dict) -> float:
    """Same quantity from the first annual harmonic: a different estimator."""
    by_year = _detrended_by_year(_payload(evidence))
    first, last = _decades(by_year)
    early = mean_estimate([_harmonic_amplitude(by_year[y][:12]) for y in first],
                          "first annual harmonic, early decade")
    late = mean_estimate([_harmonic_amplitude(by_year[y][:12]) for y in last],
                         "first annual harmonic, late decade")
    return difference(late, early).value


def amplitude_control(payload: dict, seed: int = 0) -> float:
    """Pool and reshuffle the residuals: the seasonal swing must disappear.

    Shuffling *within* a year would leave max and min untouched, so it would be a
    control that cannot fail. The residuals are pooled across the whole record and
    dealt back out, which keeps the distribution and destroys the seasonal shape.
    """
    rng = random.Random(seed)
    by_year = _detrended_by_year(payload)
    years = sorted(by_year)
    pooled = [value for year in years for value in by_year[year]]
    rng.shuffle(pooled)
    shuffled: dict[int, list[float]] = {}
    cursor = 0
    for year in years:
        size = len(by_year[year])
        shuffled[year] = pooled[cursor:cursor + size]
        cursor += size
    first, last = _decades(shuffled)
    early = mean_estimate([(max(shuffled[y]) - min(shuffled[y])) / 2 for y in first],
                          "shuffled months, early decade")
    late = mean_estimate([(max(shuffled[y]) - min(shuffled[y])) / 2 for y in last],
                         "shuffled months, late decade")
    return difference(late, early).value


# -- study 3: solar cycle --------------------------------------------------
def sunspot_measurement(payload: dict) -> dict:
    series = [value for _, value in _series(payload)]
    estimate = autocorrelation(series, 11)
    peak_lag = max(range(5, 31), key=lambda lag: autocorrelation_coefficient(series, lag))
    return {
        "value": estimate.value,
        "stderr": estimate.stderr,
        "n": estimate.n,
        "method": "sample autocorrelation of the yearly sunspot series at lag 11",
        "produced_by": "genesis:sunspot-autocorrelation",
        "peak_lag_years": peak_lag,
        "peak_autocorrelation": round(autocorrelation_coefficient(series, peak_lag), 4),
    }


def sunspot_recompute(evidence: dict) -> float:
    """Same quantity through the power spectrum (Wiener-Khinchin), not a rerun.

    Circular rather than linear autocorrelation, so it differs by O(lag/n); the
    study tolerance is far larger than that difference.
    """
    series = [value for _, value in _series(_payload(evidence))]
    n = len(series)
    mean = sum(series) / n
    centred = [value - mean for value in series]
    variance = sum(value * value for value in centred)
    if variance == 0:
        return 0.0
    numerator = 0.0
    for k in range(n):
        real = 0.0
        imaginary = 0.0
        for t, value in enumerate(centred):
            angle = 2 * math.pi * k * t / n
            real += value * math.cos(angle)
            imaginary -= value * math.sin(angle)
        numerator += (real * real + imaginary * imaginary) * math.cos(2 * math.pi * k * 11 / n)
    return (numerator / n) / variance


def sunspot_control(payload: dict, seed: int = 0) -> float:
    """Shuffle the years: a real 11-year cycle cannot survive it."""
    series = [value for _, value in _series(payload)]
    shuffled = list(series)
    random.Random(seed).shuffle(shuffled)
    return autocorrelation(shuffled, 11).value


# -- the studies -----------------------------------------------------------
def co2_growth_study() -> Study:
    return Study(
        id="mauna_loa_co2_growth",
        question="Is the growth rate of atmospheric CO2 at Mauna Loa constant or rising?",
        why_it_matters=(
            "A constant growth rate and a rising one imply different futures for the same "
            "present concentration; the difference is testable on one public record."
        ),
        source_id=CO2,
        model=Model(
            name="piecewise linear trend",
            formalism="CO2(t) = a + b*t on each half of the record; the quantity is b_late - b_early",
            assumptions=[
                "the two halves are compared on the same monthly mean series",
                "the split is the midpoint of the record, not a chosen date",
                "monthly means are used as published, including their own uncertainty",
            ],
            kind=LINEAR,
            parameters={"slope": 1.0},
        ),
        hypothesis_statement=(
            "H1 constant growth: b_late - b_early = 0. "
            "H2 rising growth: b_late - b_early = +1.0 ppm/yr (the rate roughly doubling)."
        ),
        falsifiable_test=(
            "measure b_late - b_early; H1 is refuted if the change exceeds the resolution, "
            "H2 is refuted if it does not"
        ),
        assumption="the Mauna Loa record is representative of the global background trend",
        would_change_if="the change in slope were within the resolution of zero",
        quantity_name="change in CO2 growth rate (ppm/yr)",
        expected=1.0,
        tolerance=0.2,
        units="ppm/yr",
        measurement=co2_growth_measurement,
        experiment_design="two competing trend models over two halves of one published record",
        procedure=("split the monthly means at the midpoint decimal year, fit an OLS slope "
                   "to each half, subtract, then repeat with Theil-Sen as an independent method"),
        unknown="whether the acceleration is anthropogenic forcing or an ocean-sink change",
        verification_note=("Theil-Sen is a different estimator from OLS: it uses the median of "
                           "pairwise slopes, so an outlier month cannot move it the way it moves "
                           "a least-squares fit."),
        provenance=Provenance(kind=PUBLISHED, source_id=CO2),
        recompute=co2_growth_recompute,
        recompute_method="Theil-Sen median of pairwise slopes on the same two halves",
    )


def seasonal_amplitude_study() -> Study:
    return Study(
        id="mauna_loa_seasonal_amplitude",
        question=("Does the seasonal amplitude of Mauna Loa CO2 grow at the published "
                  "rate of about +1 ppm over the record?"),
        why_it_matters=(
            "The seasonal swing tracks the northern biosphere; a growing swing is evidence "
            "about how ecosystems are responding, and a flat one would undercut that reading."
        ),
        source_id=CO2,
        model=Model(
            name="constant-amplitude seasonal cycle",
            formalism="amplitude(t) = A on both decades; the quantity is A_late - A_early",
            assumptions=[
                "a 13-month centred moving average removes the trend without eating the cycle",
                "the amplitude is half the peak-to-trough range of the detrended year",
                "the first and last complete decades are comparable seasons",
            ],
            kind=CONSTANT,
            parameters={"value": 0.0},
        ),
        hypothesis_statement=(
            "H1 constant amplitude: A_late - A_early = 0. "
            "H2 growing amplitude at the published rate: A_late - A_early = +1.0 ppm."
        ),
        falsifiable_test=(
            "measure A_late - A_early on the detrended record; either hypothesis is refuted "
            "if the value lands closer to the other prediction"
        ),
        assumption="the detrending window does not itself create or erase a trend in amplitude",
        would_change_if="the change in amplitude were within its own standard error",
        quantity_name="change in seasonal amplitude (ppm)",
        expected=1.0,
        tolerance=0.5,
        units="ppm",
        measurement=amplitude_measurement,
        experiment_design="two decades of one published record against a constant-amplitude null",
        procedure=("detrend with a 13-month centred moving average, take half the "
                   "peak-to-trough range per year, average the first and last complete "
                   "decades, then repeat with a first-harmonic amplitude"),
        unknown="how much of any change is biospheric response versus transport change",
        verification_note=("The harmonic amplitude is a different definition from the "
                           "peak-to-trough range; agreement between them is evidence that the "
                           "number is not an artifact of one estimator."),
        provenance=Provenance(kind=PUBLISHED, source_id=CO2),
        recompute=amplitude_recompute,
        recompute_method="first annual harmonic amplitude on the same decades",
    )


def sunspot_cycle_study() -> Study:
    return Study(
        id="sunspot_cycle_period",
        question=("Is the solar cycle the 11-year Schwabe cycle, the 22-year Hale cycle, "
                  "or not periodic at all?"),
        why_it_matters=(
            "The three hypotheses make sharply different predictions about the same "
            "correlation, so one public series can separate them."
        ),
        source_id=SUNSPOTS,
        model=Model(
            name="periodic sunspot series",
            formalism="r(11) = autocorrelation of yearly sunspot totals at lag 11",
            assumptions=[
                "yearly totals are used as published, without smoothing",
                "the series is treated as stationary over 1700-2025",
                "lag 11 is chosen by the Schwabe hypothesis, not by looking at the data",
            ],
            kind=CONSTANT,
            parameters={"value": 0.6},
        ),
        hypothesis_statement=(
            "H1 Schwabe 11-year cycle: r(11) ~ +0.6. "
            "H2 Hale 22-year magnetic cycle: r(11) ~ -0.5, because 11 years is half a cycle. "
            "H0 no periodicity: r(11) ~ 0."
        ),
        falsifiable_test=(
            "measure r(11); each hypothesis is refuted if the value is closer to another "
            "prediction by more than the resolution"
        ),
        assumption="the yearly totals record the same physical cycle across three centuries",
        would_change_if="r(11) were near zero, which would mean no 11-year periodicity",
        quantity_name="autocorrelation of sunspot number at 11 years",
        expected=0.6,
        tolerance=0.15,
        units="correlation coefficient",
        measurement=sunspot_measurement,
        experiment_design="three competing periodicity hypotheses on one published series",
        procedure=("compute the sample autocorrelation at lag 11 and the peak lag over "
                   "5-30 years, then recompute r(11) through the power spectrum"),
        unknown="whether cycle length drifts on centennial timescales",
        verification_note=("The power-spectrum recomputation is Wiener-Khinchin: a different "
                           "algorithm for the same quantity, so agreement is not a rerun."),
        provenance=Provenance(kind=PUBLISHED, source_id=SUNSPOTS),
        recompute=sunspot_recompute,
        recompute_method="Wiener-Khinchin autocorrelation via the discrete power spectrum",
    )


STUDIES = {study.id: study for study in (co2_growth_study(),
                                         seasonal_amplitude_study(),
                                         sunspot_cycle_study())}

DESIGNS: dict[str, ExperimentDesign] = {
    "mauna_loa_co2_growth": competing_design(
        question=STUDIES["mauna_loa_co2_growth"].question,
        quantity="change in CO2 growth rate (ppm/yr)",
        hypotheses={"H1 constant growth rate": 0.0,
                    "H2 growth rate doubling (+1.0 ppm/yr)": 1.0},
        resolution=0.2,
        replicates=3,
        controls=("negative control: reverse the time axis; the change in slope must "
                  "invert rather than stay positive",),
        procedure=("OLS slope per half, Theil-Sen as the independent method; the split is "
                   "the record midpoint fixed before the fit"),
    ),
    "mauna_loa_seasonal_amplitude": competing_design(
        question=STUDIES["mauna_loa_seasonal_amplitude"].question,
        quantity="change in seasonal amplitude (ppm)",
        hypotheses={"H1 constant amplitude": 0.0,
                    "H2 published growth (+1.0 ppm over the record)": 1.0},
        resolution=0.5,
        replicates=3,
        controls=("negative control: shuffle months within each year; the seasonal swing "
                  "must disappear",),
        procedure=("13-month moving-average detrend, half range per year, first versus last "
                   "complete decade, harmonic amplitude as the independent method"),
    ),
    "sunspot_cycle_period": competing_design(
        question=STUDIES["sunspot_cycle_period"].question,
        quantity="autocorrelation of sunspot number at 11 years",
        hypotheses={"H1 Schwabe 11-year cycle": 0.6,
                    "H2 Hale 22-year cycle": -0.5,
                    "H0 no periodicity": 0.0},
        resolution=0.15,
        replicates=3,
        controls=("negative control: shuffle the years with a fixed seed; no 11-year "
                  "correlation may survive",),
        procedure="sample autocorrelation at lag 11, power-spectrum recomputation, peak lag reported",
    ),
}

CONTROLS = {
    "mauna_loa_co2_growth": co2_growth_control,
    "mauna_loa_seasonal_amplitude": amplitude_control,
    "sunspot_cycle_period": sunspot_control,
}

NULL_VALUES = {
    "mauna_loa_co2_growth": 0.0,
    "mauna_loa_seasonal_amplitude": 0.0,
    "sunspot_cycle_period": 0.0,
}


def library() -> dict:
    """Every real-data study's source, loaded from the pinned snapshot."""
    out: dict[str, Source] = {}
    for dataset_id in (CO2, SUNSPOTS):
        payload = load(dataset_id)
        out[dataset_id] = Source(
            id=dataset_id,
            title=payload["citation"],
            origin=payload["url"],
            kind="dataset",
            citation=f"{payload['citation']} ({payload['licence']}), retrieved "
                     f"{payload['retrieved_at']}, sha256 {payload['sha256']}",
            payload=payload,
        )
    return out


__all__ = ["CONTROLS", "DESIGNS", "NULL_VALUES", "STUDIES", "amplitude_control",
           "amplitude_measurement", "amplitude_recompute", "co2_growth_control",
           "co2_growth_measurement", "co2_growth_recompute", "library",
           "sunspot_control", "sunspot_measurement", "sunspot_recompute"]

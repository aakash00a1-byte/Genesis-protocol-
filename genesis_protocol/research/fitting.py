"""Measurement: turning numbers into a fitted quantity with an honest error bar.

Every fit here is closed-form and deterministic, so a reported exponent can be
recomputed by anyone. Two estimators are provided for the same quantity on
purpose: the pipeline can then verify a fit with a *different* method instead of
asking the same code whether it agrees with itself.
"""

from __future__ import annotations

import math


class FitError(ValueError):
    """The data cannot support the requested fit."""


def mean(values: list[float]) -> float:
    if not values:
        raise FitError("mean of an empty series")
    return sum(values) / len(values)


def stdev(values: list[float]) -> float:
    if len(values) < 2:
        raise FitError("a spread needs at least two points")
    m = mean(values)
    return math.sqrt(sum((v - m) ** 2 for v in values) / (len(values) - 1))


def least_squares_line(xs: list[float], ys: list[float]) -> dict:
    """Ordinary least squares for y = slope*x + intercept."""
    if len(xs) != len(ys) or len(xs) < 3:
        raise FitError("least squares needs at least three paired points")
    mx, my = mean(xs), mean(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx == 0:
        raise FitError("all x values are identical; no slope is defined")
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True))
    slope = sxy / sxx
    intercept = my - slope * mx
    ss_tot = sum((y - my) ** 2 for y in ys)
    ss_res = sum((y - (slope * x + intercept)) ** 2 for x, y in zip(xs, ys, strict=True))
    r2 = 1.0 - ss_res / ss_tot if ss_tot else 1.0
    return {"slope": slope, "intercept": intercept, "r2": r2,
            "residual_rms": math.sqrt(ss_res / len(xs))}


def fit_power_law(xs: list[float], ys: list[float]) -> dict:
    """Fit y = k * x^n by least squares in log space."""
    if any(x <= 0 for x in xs) or any(y <= 0 for y in ys):
        raise FitError("a power law fit needs strictly positive x and y")
    line = least_squares_line([math.log(x) for x in xs], [math.log(y) for y in ys])
    return {"exponent": line["slope"], "log_constant": line["intercept"],
            "constant": math.exp(line["intercept"]), "r2": line["r2"],
            "residual_rms": line["residual_rms"], "n_points": len(xs),
            "method": "log-log least squares"}


def two_point_exponent(xs: list[float], ys: list[float]) -> dict:
    """An independent estimator: the exponent from the widest pair of points."""
    if len(xs) != len(ys) or len(xs) < 2:
        raise FitError("two points are needed")
    pairs = sorted(zip(xs, ys, strict=True), key=lambda p: p[0])
    (x_lo, y_lo), (x_hi, y_hi) = pairs[0], pairs[-1]
    if x_lo <= 0 or y_lo <= 0 or x_lo == x_hi:
        raise FitError("the endpoint ratio is not defined")
    return {"exponent": math.log(y_hi / y_lo) / math.log(x_hi / x_lo),
            "n_points": 2, "method": "widest-pair ratio"}


def exponential_decay_constant(times: list[float], counts: list[float]) -> dict:
    """Fit N(t) = N0 * exp(-lambda t) and report the half-life."""
    if any(c <= 0 for c in counts):
        raise FitError("decay counts must be positive to take a logarithm")
    line = least_squares_line(times, [math.log(c) for c in counts])
    decay = -line["slope"]
    if decay <= 0:
        raise FitError("the fitted decay constant is not positive; the data does not decay")
    return {"decay_constant": decay, "half_life": math.log(2) / decay,
            "r2": line["r2"], "method": "log-linear least squares"}


def relative_error(actual: float, expected: float) -> float:
    if expected == 0:
        raise FitError("relative error against zero is undefined")
    return abs(actual - expected) / abs(expected)

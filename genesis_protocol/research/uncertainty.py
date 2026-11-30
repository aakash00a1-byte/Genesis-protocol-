"""Uncertainty, so a number is never reported as if it were exact.

Every quantity this pipeline measures carries a standard error and the number of
observations behind it. Two estimates can then be compared on their own terms
(``z``) instead of on the eye, and a difference smaller than its own uncertainty
cannot be written up as a result.

The estimators here are deliberately plain and standard-library only: ordinary
least squares, Theil-Sen (median of pairwise slopes, robust to outliers), and
Bartlett's standard error for an autocorrelation. They are the two independent
methods the real-data studies cross-check each other with.
"""
from __future__ import annotations

import math
import statistics
from dataclasses import dataclass


class UncertaintyError(ValueError):
    """An estimate was requested from data that cannot support one."""


@dataclass(frozen=True)
class Estimate:
    """A measured value, its standard error, and how both were obtained."""

    value: float
    stderr: float
    n: int
    method: str

    def __post_init__(self) -> None:
        if not math.isfinite(self.value):
            raise UncertaintyError("an estimate needs a finite value")
        if self.stderr < 0 or not math.isfinite(self.stderr):
            raise UncertaintyError("a standard error must be finite and non-negative")
        if self.n < 0:
            raise UncertaintyError("n cannot be negative")

    def ci95(self) -> tuple[float, float]:
        half = 1.96 * self.stderr
        return self.value - half, self.value + half

    def z(self, other: Estimate) -> float:
        """How far apart two estimates are, in combined standard errors."""
        combined = math.hypot(self.stderr, other.stderr)
        if combined == 0:
            return 0.0 if self.value == other.value else math.inf
        return abs(self.value - other.value) / combined

    def agrees_with(self, other: Estimate, *, max_z: float = 3.0) -> bool:
        return self.z(other) <= max_z

    def to_dict(self) -> dict:
        low, high = self.ci95()
        return {"value": self.value, "stderr": self.stderr, "n": self.n,
                "method": self.method, "ci95": [low, high]}


def ols_slope(xs: list[float], ys: list[float]) -> Estimate:
    """Ordinary least squares slope, with the textbook standard error."""
    n = len(xs)
    if n != len(ys) or n < 3:
        raise UncertaintyError("ols_slope needs at least three paired points")
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n
    sxx = sum((x - mean_x) ** 2 for x in xs)
    if sxx == 0:
        raise UncertaintyError("ols_slope needs variation in x")
    sxy = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys, strict=True))
    slope = sxy / sxx
    residual_var = sum((y - (mean_y + slope * (x - mean_x))) ** 2
                       for x, y in zip(xs, ys, strict=True)) / (n - 2)
    return Estimate(slope, math.sqrt(residual_var / sxx), n, "ordinary least squares")


def theil_sen_slope(xs: list[float], ys: list[float]) -> Estimate:
    """Median of pairwise slopes: a different estimator, robust to outliers.

    The standard error comes from the spread of the pairwise slopes, which is
    honest about how much the answer depends on which points were included.
    """
    n = len(xs)
    if n != len(ys) or n < 3:
        raise UncertaintyError("theil_sen_slope needs at least three paired points")
    slopes = [
        (ys[j] - ys[i]) / (xs[j] - xs[i])
        for i in range(n) for j in range(i + 1, n)
        if xs[j] != xs[i]
    ]
    if not slopes:
        raise UncertaintyError("theil_sen_slope needs variation in x")
    median = statistics.median(slopes)
    spread = statistics.median([abs(slope - median) for slope in slopes]) * 1.4826
    return Estimate(median, spread / math.sqrt(len(slopes)), len(slopes),
                    "Theil-Sen median of pairwise slopes")


def autocorrelation(series: list[float], lag: int) -> Estimate:
    """Sample autocorrelation at ``lag``, with Bartlett's standard error."""
    n = len(series)
    if lag <= 0 or lag >= n:
        raise UncertaintyError("lag must be inside the series")
    mean = sum(series) / n
    variance = sum((value - mean) ** 2 for value in series)
    if variance == 0:
        raise UncertaintyError("a constant series has no autocorrelation")
    numerator = sum((series[i] - mean) * (series[i + lag] - mean)
                    for i in range(n - lag))
    r = numerator / variance
    # Bartlett: Var(r_k) ~ (1 + 2 * sum_{j<k} r_j^2) / n
    inner = sum(autocorrelation_coefficient(series, j) ** 2 for j in range(1, lag))
    stderr = math.sqrt(max(0.0, (1.0 + 2.0 * inner) / n))
    return Estimate(r, stderr, n, f"sample autocorrelation at lag {lag} (Bartlett SE)")


def autocorrelation_coefficient(series: list[float], lag: int) -> float:
    """The coefficient alone, without its error (used inside the SE itself)."""
    n = len(series)
    mean = sum(series) / n
    variance = sum((value - mean) ** 2 for value in series)
    if variance == 0:
        return 0.0
    return sum((series[i] - mean) * (series[i + lag] - mean)
               for i in range(n - lag)) / variance


def difference(a: Estimate, b: Estimate) -> Estimate:
    """``a - b`` with errors added in quadrature."""
    return Estimate(a.value - b.value, math.hypot(a.stderr, b.stderr),
                    min(a.n, b.n), f"difference of {a.method} and {b.method}")


def ratio(numerator: Estimate, denominator: Estimate) -> Estimate:
    """``numerator / denominator`` with first-order error propagation."""
    if denominator.value == 0:
        raise UncertaintyError("cannot form a ratio with a zero denominator")
    value = numerator.value / denominator.value
    relative = math.hypot(numerator.stderr / numerator.value if numerator.value else 0.0,
                          denominator.stderr / denominator.value)
    return Estimate(value, abs(value) * relative, min(numerator.n, denominator.n),
                    f"ratio of {numerator.method} and {denominator.method}")


def mean_estimate(values: list[float], method: str) -> Estimate:
    """Mean with the standard error of the mean."""
    if len(values) < 2:
        raise UncertaintyError("a mean needs at least two values")
    return Estimate(statistics.mean(values),
                    statistics.stdev(values) / math.sqrt(len(values)),
                    len(values), method)


__all__ = ["Estimate", "UncertaintyError", "autocorrelation",
           "autocorrelation_coefficient", "difference", "mean_estimate",
           "ols_slope", "ratio", "theil_sen_slope"]

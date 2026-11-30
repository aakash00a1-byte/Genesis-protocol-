"""Simulation: a real integrator, so a model can be tested instead of quoted.

The pendulum is the useful first case because the textbook formula
``T = 2*pi*sqrt(L/g)`` is an *approximation* valid at small amplitude. A pipeline
that only ever reproduces the formula cannot tell the difference between the
model and the world; this integrator can, which is what makes the amplitude
question falsifiable rather than rhetorical.

Deterministic by construction: fixed step, no randomness, so a reported period
is reproducible bit for bit.
"""

from __future__ import annotations

import math


class SimulationError(ValueError):
    """The integration could not produce a usable measurement."""


def rk4(f, y0: list[float], t0: float, t1: float, dt: float) -> list[tuple[float, list[float]]]:
    """Classic fourth-order Runge-Kutta over a fixed grid."""
    if dt <= 0:
        raise SimulationError("the step size must be positive")
    if t1 <= t0:
        raise SimulationError("the end time must be after the start time")
    steps = int(round((t1 - t0) / dt))
    if steps < 2:
        raise SimulationError("the interval is too short for the chosen step")

    y = list(y0)
    t = t0
    trace = [(t, list(y))]
    for _ in range(steps):
        k1 = f(t, y)
        k2 = f(t + dt / 2, [yi + dt / 2 * ki for yi, ki in zip(y, k1, strict=True)])
        k3 = f(t + dt / 2, [yi + dt / 2 * ki for yi, ki in zip(y, k2, strict=True)])
        k4 = f(t + dt, [yi + dt * ki for yi, ki in zip(y, k3, strict=True)])
        y = [yi + dt / 6 * (a + 2 * b + 2 * c + d)
             for yi, a, b, c, d in zip(y, k1, k2, k3, k4, strict=True)]
        t += dt
        trace.append((t, list(y)))
    return trace


def pendulum_period(length_m: float, g: float, amplitude_rad: float,
                    dt: float = 1e-4, max_periods: int = 5) -> dict:
    """Measure the period of a nonlinear pendulum from upward zero crossings.

    Returns the measured period, the small-angle prediction and the ratio, so a
    caller can see the model error rather than take it on faith.
    """
    if length_m <= 0 or g <= 0:
        raise SimulationError("length and gravity must be positive")
    if not (0 < amplitude_rad < math.pi / 2):
        raise SimulationError("amplitude must be between 0 and pi/2 radians")

    def field(_t, state):
        theta, omega = state
        return [omega, -(g / length_m) * math.sin(theta)]

    small_angle = 2 * math.pi * math.sqrt(length_m / g)
    # generous horizon: a large amplitude is slower than the small-angle guess
    horizon = small_angle * (max_periods + 2) * (1 + amplitude_rad ** 2)
    trace = rk4(field, [amplitude_rad, 0.0], 0.0, horizon, dt)

    crossings: list[float] = []
    # deliberately offset by one: each pair is (previous step, current step)
    for (t_prev, y_prev), (t_now, y_now) in zip(trace, trace[1:]):  # noqa: B905
        theta_prev, theta_now = y_prev[0], y_now[0]
        if theta_prev < 0 <= theta_now:  # upward crossing through equilibrium
            span = theta_now - theta_prev
            frac = -theta_prev / span if span else 0.0
            crossings.append(t_prev + frac * (t_now - t_prev))

    if len(crossings) < 3:
        raise SimulationError("not enough zero crossings to measure a period")

    periods = [b - a for a, b in zip(crossings, crossings[1:])]  # noqa: B905
    measured = sum(periods) / len(periods)
    return {
        "measured_period": measured,
        "small_angle_period": small_angle,
        "ratio": measured / small_angle,
        "periods_observed": len(periods),
        "amplitude_rad": amplitude_rad,
        "dt": dt,
        "method": "rk4 nonlinear pendulum, zero-crossing timing",
    }

"""Mathematical models, written down so they can be wrong in public.

A model here is a formalism plus its assumptions plus a way to predict a
quantity. The assumptions are not decoration: they are the part a reader needs in
order to know when the model stops applying (a small-angle formula is not a law
of pendulums, it is a law of *small* pendulums).

Each model hashes to a stable ``spec_hash`` so a report can state exactly which
model produced its numbers.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field

POWER_LAW = "power_law"
LINEAR = "linear"
CONSTANT = "constant"


class ModelError(ValueError):
    """The model cannot produce the requested prediction."""


@dataclass
class Model:
    name: str
    formalism: str
    assumptions: list[str] = field(default_factory=list)
    kind: str = CONSTANT
    parameters: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.name.strip() or not self.formalism.strip():
            raise ModelError("a model needs a name and a formalism")
        if not self.assumptions:
            raise ModelError(
                "a model without stated assumptions is a belief; name what it assumes")
        if self.kind not in (POWER_LAW, LINEAR, CONSTANT):
            raise ModelError(f"unknown model kind '{self.kind}'")

    def predict(self, x: float) -> float:
        if self.kind == POWER_LAW:
            return self.parameters["constant"] * x ** self.parameters["exponent"]
        if self.kind == LINEAR:
            return self.parameters["slope"] * x
        return self.parameters["value"]

    @property
    def spec_hash(self) -> str:
        blob = json.dumps(
            {"name": self.name, "formalism": self.formalism, "kind": self.kind,
             "parameters": self.parameters, "assumptions": self.assumptions},
            sort_keys=True, separators=(",", ":"), default=str)
        return hashlib.sha256(blob.encode()).hexdigest()

    def to_dict(self) -> dict:
        return {"name": self.name, "formalism": self.formalism, "kind": self.kind,
                "parameters": dict(self.parameters), "assumptions": list(self.assumptions),
                "spec_hash": self.spec_hash}


def kepler_third_law() -> Model:
    return Model(
        name="Kepler III (fitted)",
        formalism="P = k * a^n, with n fitted from the published (a, P) pairs",
        assumptions=[
            "the eight planets are bound two-body orbits about one dominant mass",
            "mutual perturbations and relativistic corrections are negligible at this precision",
            "a and P are taken from one consistent published table",
        ],
        kind=POWER_LAW,
        parameters={"constant": 1.0, "exponent": 1.0},
    )


def small_angle_pendulum() -> Model:
    return Model(
        name="Pendulum, small-angle",
        formalism="T = 2*pi*sqrt(L/g)",
        assumptions=[
            "amplitude is small enough that sin(theta) ~ theta",
            "the rod is massless and rigid and the bob is a point mass",
            "damping is negligible",
        ],
        kind=CONSTANT,
        parameters={"value": 2 * math.pi * math.sqrt(1.0 / 9.80665)},
    )


def free_fall() -> Model:
    return Model(
        name="Free fall, constant g",
        formalism="s = 0.5 * g * t^2",
        assumptions=[
            "air resistance is negligible",
            "g is constant over the drop height",
            "the object starts from rest",
        ],
        kind="power_law",
        parameters={"constant": 0.5 * 9.80665, "exponent": 2.0},
    )


def exponential_decay() -> Model:
    return Model(
        name="Radioactive decay, single species",
        formalism="N(t) = N0 * exp(-ln(2) * t / T_half)",
        assumptions=[
            "one decaying isotope dominates the sample",
            "the decay constant is time-independent",
            "background and detection efficiency are constant",
        ],
        kind=CONSTANT,
        parameters={"value": 8.0252},
    )


def ideal_gas() -> Model:
    return Model(
        name="Ideal gas law",
        formalism="P*V = n*R*T",
        assumptions=[
            "the gas is dilute enough to ignore molecular volume",
            "intermolecular forces are negligible",
            "the gas is in thermal equilibrium",
        ],
        kind=CONSTANT,
        parameters={"value": 8.31446261815324},
    )

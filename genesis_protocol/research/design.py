"""Experiment design: a design that cannot tell the hypotheses apart is refused.

The research engine verifies a number against an independent recomputation, but
it never asked whether the experiment could have *falsified* anything. A design
in which every candidate hypothesis predicts the same value within the
measurement's resolution produces a confirmation no matter what is measured, so
it is not an experiment - it is a ritual.

This module makes that explicit and fail-closed:

* at least two competing predictions, and their separation must exceed the
  measurement resolution;
* at least two replicates, because a single run cannot be reproduced;
* at least one named negative control, so "the effect appeared" has a baseline
  that must not show it;
* a stopping rule stated before the run, not chosen after seeing the data.
"""
from __future__ import annotations

from dataclasses import dataclass


class DesignError(ValueError):
    """The design cannot falsify anything, or is missing a required element."""


@dataclass(frozen=True)
class Prediction:
    """What one candidate hypothesis says the measured quantity will be."""

    hypothesis: str
    value: float


@dataclass(frozen=True)
class ExperimentDesign:
    """A design, with the numbers that decide whether it discriminates."""

    question: str
    quantity: str
    predictions: tuple[Prediction, ...]
    resolution: float
    replicates: int
    controls: tuple[str, ...]
    stopping_rule: str
    procedure: str = ""

    def __post_init__(self) -> None:
        # A bare string is a caller slip (a missing comma). Coerce it, so one
        # control never becomes a list of single characters in a report.
        if isinstance(self.controls, str):
            object.__setattr__(self, "controls", (self.controls,))

    def separation(self) -> float:
        """The gap between the most extreme predictions, in the quantity's units."""
        values = [prediction.value for prediction in self.predictions]
        if len(values) < 2:
            return 0.0
        return max(values) - min(values)

    def discriminating(self) -> bool:
        """True only when the predictions are further apart than the resolution."""
        return len(self.predictions) >= 2 and self.separation() > self.resolution

    def validate(self) -> None:
        """Raise ``DesignError`` unless the design could falsify something."""
        if not self.question.strip():
            raise DesignError("a design needs the question it answers")
        if not self.quantity.strip():
            raise DesignError("a design needs the quantity it measures")
        if len(self.predictions) < 2:
            raise DesignError(
                "a design needs at least two competing predictions; with one there "
                "is nothing to discriminate against"
            )
        names = [prediction.hypothesis.strip() for prediction in self.predictions]
        if len(set(names)) != len(names) or not all(names):
            raise DesignError("every prediction needs a distinct named hypothesis")
        if self.resolution <= 0:
            raise DesignError("resolution must be positive; it is the smallest measurable gap")
        if not self.discriminating():
            raise DesignError(
                f"the competing predictions differ by {self.separation():.6g} "
                f"{self.quantity}, which the design's resolution ({self.resolution:.6g}) "
                "cannot separate: the experiment would confirm every candidate equally"
            )
        if self.replicates < 2:
            raise DesignError(
                f"replicates={self.replicates}: a single run cannot be reproduced, "
                "so a deviation cannot be attributed to the hypothesis rather than noise"
            )
        if not [control for control in self.controls if control.strip()]:
            raise DesignError(
                "the design needs at least one negative control: a condition where the "
                "effect must be absent, or a positive result proves nothing"
            )
        if not self.stopping_rule.strip():
            raise DesignError(
                "the stopping rule must be stated before the run; choosing when to stop "
                "after seeing the data is how a null result becomes a discovery"
            )

    def falsification_plan(self) -> dict:
        """What result would refute each hypothesis, stated up front."""
        self.validate()
        plan = {}
        for prediction in self.predictions:
            nearest = min(
                (other.value for other in self.predictions if other.hypothesis != prediction.hypothesis),
                key=lambda value: abs(value - prediction.value),
                default=prediction.value,
            )
            plan[prediction.hypothesis] = {
                "prediction": prediction.value,
                "refuted_if": (
                    f"the measured {self.quantity} lands closer to {nearest:.6g} than to "
                    f"{prediction.value:.6g}, or outside the stated resolution"
                ),
            }
        return plan

    def to_dict(self) -> dict:
        return {
            "question": self.question,
            "quantity": self.quantity,
            "predictions": [
                {"hypothesis": p.hypothesis, "value": p.value} for p in self.predictions
            ],
            "resolution": self.resolution,
            "replicates": self.replicates,
            "controls": list(self.controls),
            "stopping_rule": self.stopping_rule,
            "procedure": self.procedure,
            "separation": self.separation(),
            "discriminating": self.discriminating(),
            "falsification_plan": self.falsification_plan(),
        }


def competing_design(
    *,
    question: str,
    quantity: str,
    hypotheses: dict[str, float],
    resolution: float,
    replicates: int = 3,
    controls: tuple[str, ...] = ("negative control: same procedure without the effect",),
    stopping_rule: str = "stop after the planned replicates; no early stop on a favourable value",
    procedure: str = "",
) -> ExperimentDesign:
    """Build and validate a design from ``{hypothesis: predicted value}``."""
    design = ExperimentDesign(
        question=question,
        quantity=quantity,
        predictions=tuple(
            Prediction(hypothesis=name, value=float(value))
            for name, value in hypotheses.items()
        ),
        resolution=resolution,
        replicates=replicates,
        controls=controls,
        stopping_rule=stopping_rule,
        procedure=procedure,
    )
    design.validate()
    return design


__all__ = ["DesignError", "ExperimentDesign", "Prediction", "competing_design"]

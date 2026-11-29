"""Independent verification: the thing that decides whether a claim may exist.

Two refusals carry this module:

* **A producer cannot verify itself.** ``checker`` and ``produced_by`` must name
  different actors, or the verification raises instead of passing.
* **A failed check is a result, not an error to hide.** It returns
  ``passed=False`` with the numbers, so the caller must record a refutation.

``CrossMethodVerifier`` adds the second layer: two *different* methods computing
the same quantity is evidence, one method run twice is not.
"""

from __future__ import annotations

from dataclasses import dataclass, field


class SelfVerificationError(ValueError):
    """A producer tried to verify its own output."""


@dataclass
class VerificationResult:
    checker: str
    produced_by: str
    method: str
    passed: bool
    independent: bool
    expected: float
    actual: float
    tolerance: float
    detail: str = ""
    evidence: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "checker": self.checker, "produced_by": self.produced_by,
            "method": self.method, "passed": self.passed,
            "independent": self.independent, "expected": self.expected,
            "actual": self.actual, "tolerance": self.tolerance,
            "detail": self.detail, "evidence": dict(self.evidence),
        }


class IndependentVerifier:
    """Compares a produced value against an expected one, from a separate actor."""

    def __init__(self, checker: str) -> None:
        if not checker.strip():
            raise SelfVerificationError("a verifier needs a name")
        self.checker = checker.strip()

    def verify(self, *, expected: float, actual: float, tolerance: float,
               produced_by: str, method: str,
               evidence: dict | None = None) -> VerificationResult:
        if not produced_by.strip():
            raise SelfVerificationError("the producing actor must be named")
        if produced_by.strip().lower() == self.checker.lower():
            raise SelfVerificationError(
                f"'{self.checker}' cannot verify its own output")
        if tolerance < 0:
            raise ValueError("a tolerance cannot be negative")
        gap = abs(actual - expected)
        passed = gap <= tolerance
        return VerificationResult(
            checker=self.checker, produced_by=produced_by.strip(), method=method,
            passed=passed, independent=True, expected=expected, actual=actual,
            tolerance=tolerance,
            detail=(f"|{actual:.6g} - {expected:.6g}| = {gap:.3g} "
                    f"{'<=' if passed else '>'} {tolerance:.3g}"),
            evidence=dict(evidence or {}),
        )


class CrossMethodVerifier:
    """Verifies a quantity by agreement between two independent methods."""

    def __init__(self, checker: str) -> None:
        self.checker = checker.strip()
        if not self.checker:
            raise SelfVerificationError("a verifier needs a name")

    def agree(self, *, primary: dict, secondary: dict, tolerance: float,
              produced_by: str) -> VerificationResult:
        for label, result in (("primary", primary), ("secondary", secondary)):
            if "exponent" not in result and "value" not in result:
                raise ValueError(f"the {label} result carries no 'exponent' or 'value'")
        if primary.get("method") and primary.get("method") == secondary.get("method"):
            raise SelfVerificationError(
                "the two methods are the same method; that is not a cross-check")
        a = primary.get("exponent", primary.get("value"))
        b = secondary.get("exponent", secondary.get("value"))
        gap = abs(a - b)
        passed = gap <= tolerance
        return VerificationResult(
            checker=self.checker, produced_by=produced_by,
            method=f"{primary.get('method')} vs {secondary.get('method')}",
            passed=passed, independent=True, expected=a, actual=b, tolerance=tolerance,
            detail=(f"method gap |{a:.6g} - {b:.6g}| = {gap:.3g} "
                    f"{'<=' if passed else '>'} {tolerance:.3g}"),
            evidence={"primary": primary, "secondary": secondary},
        )

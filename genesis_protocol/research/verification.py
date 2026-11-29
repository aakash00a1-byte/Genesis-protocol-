"""Independent verification: the thing that decides whether a claim may exist.

Three refusals carry this module:

* **A producer cannot verify itself.** ``checker`` and ``produced_by`` must name
  different actors, or the verification raises instead of passing.
* **A different name is not a different method.** When the producer's method is
  known, the verifier refuses to re-run it under another label.
* **A number the caller asserts is not a verification.** Independence requires a
  ``recompute`` callable that the verifier itself runs over the evidence; if the
  caller's value disagrees with that recomputation the verification raises. With
  no recomputation the result is honest about it: ``independent=False``, and the
  engine will not let it support a claim.

A failed check is a result, not an error to hide: it returns ``passed=False`` with
the numbers, so the caller must record a refutation.

What this cannot do, stated plainly: the recomputation is caller-supplied code
running in the caller's process. A caller who writes a recomputation that returns
the value it was told to produce defeats it. This closes the cheap forgeries -
a renamed producer, a second run of the same method, a bare
``{"passed": true}`` - and records the method and inputs used, so a human can
check the claim. It is not a proof against a hostile author.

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
               producer_method: str | None = None,
               evidence: dict | None = None,
               recompute=None) -> VerificationResult:
        if not produced_by.strip():
            raise SelfVerificationError("the producing actor must be named")
        if produced_by.strip().lower() == self.checker.lower():
            raise SelfVerificationError(
                f"'{self.checker}' cannot verify its own output")
        if tolerance < 0:
            raise ValueError("a tolerance cannot be negative")
        if producer_method and method and \
                producer_method.strip().lower() == method.strip().lower():
            raise SelfVerificationError(
                f"the check runs the producer's own method ('{method}'); a "
                "different verifier name does not make it independent")

        independent = False
        note = ("; no independent recomputation was supplied, so this is a "
                "comparison, not a verification")
        if recompute is not None:
            recomputed = float(recompute(dict(evidence or {})))
            if abs(recomputed - float(actual)) > max(tolerance, 1e-9):
                raise SelfVerificationError(
                    f"the reported value {float(actual):.12g} disagrees with the "
                    f"independent recomputation {recomputed:.12g}")
            actual = recomputed
            independent = True
            note = "; value recomputed independently from the evidence"

        gap = abs(actual - expected)
        passed = gap <= tolerance
        return VerificationResult(
            checker=self.checker, produced_by=produced_by.strip(), method=method,
            passed=passed, independent=independent, expected=expected, actual=actual,
            tolerance=tolerance,
            detail=(f"|{actual:.6g} - {expected:.6g}| = {gap:.3g} "
                    f"{'<=' if passed else '>'} {tolerance:.3g}{note}"),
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

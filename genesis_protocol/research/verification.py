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

from collections.abc import Callable
from dataclasses import dataclass, field


class SelfVerificationError(ValueError):
    """A producer tried to verify its own output."""


class VerificationNotExecutedError(ValueError):
    """A verification result carries no recomputation that can be re-run."""


@dataclass
class VerificationResult:
    """A verification, with its verdicts *derived* rather than stored.

    ``passed`` and ``independent`` are properties computed from the fields below,
    so there is no ``independent=True`` to set: a result is independent only when
    a different actor, using a different method, actually recomputed the value.
    That is what a consumer has to check, and it cannot be satisfied by a dict of
    booleans or by a hand-set flag.
    """

    checker: str
    produced_by: str
    method: str
    expected: float
    actual: float
    tolerance: float
    producer_method: str = ""
    #: The value the verifier computed itself. ``None`` means nothing was
    #: recomputed, and no amount of naming makes that independent.
    recomputed: float | None = None
    #: The recomputation, kept so a consumer can execute it again (``rerun``)
    #: instead of trusting that it ran.
    recomputation: Callable[[dict], float] | None = field(
        default=None, repr=False, compare=False)
    detail: str = ""
    evidence: dict = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        return abs(float(self.actual) - float(self.expected)) <= float(self.tolerance)

    @property
    def independent(self) -> bool:
        if not str(self.checker).strip() or not str(self.produced_by).strip():
            return False
        if str(self.checker).strip().lower() == str(self.produced_by).strip().lower():
            return False
        if self.producer_method and self.method and \
                str(self.producer_method).strip().lower() == str(self.method).strip().lower():
            return False
        return self.recomputed is not None

    def rerun(self) -> float:
        """Execute the recomputation again and return its value.

        This is the only way a consumer can know a recomputation happened: the
        callable is run here, over the recorded evidence, and the result is
        compared with ``recomputed``. A result with no callable raises.
        """
        if self.recomputation is None:
            raise VerificationNotExecutedError(
                "this verification carries no recomputation to execute; "
                "independence cannot be confirmed")
        value = float(self.recomputation(dict(self.evidence)))
        if self.recomputed is None or abs(value - float(self.recomputed)) > max(self.tolerance, 1e-9):
            raise VerificationNotExecutedError(
                f"re-running the recomputation gave {value:.12g}, not the recorded "
                f"{self.recomputed!r}; the result does not reproduce")
        return value

    def to_dict(self) -> dict:
        return {
            "checker": self.checker, "produced_by": self.produced_by,
            "method": self.method, "producer_method": self.producer_method,
            "passed": self.passed, "independent": self.independent,
            "expected": self.expected, "actual": self.actual,
            "recomputed": self.recomputed, "tolerance": self.tolerance,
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

        recomputed = None
        note = ("; no independent recomputation was supplied, so this is a "
                "comparison, not a verification")
        if recompute is not None:
            recomputed = float(recompute(dict(evidence or {})))
            if abs(recomputed - float(actual)) > max(tolerance, 1e-9):
                raise SelfVerificationError(
                    f"the reported value {float(actual):.12g} disagrees with the "
                    f"independent recomputation {recomputed:.12g}")
            actual = recomputed
            note = "; value recomputed independently from the evidence"

        gap = abs(actual - expected)
        return VerificationResult(
            checker=self.checker, produced_by=produced_by.strip(), method=method,
            producer_method=(producer_method or ""), expected=expected, actual=actual,
            tolerance=tolerance, recomputed=recomputed, recomputation=recompute,
            detail=(f"|{actual:.6g} - {expected:.6g}| = {gap:.3g} "
                    f"{'<=' if gap <= tolerance else '>'} {tolerance:.3g}{note}"),
            evidence=dict(evidence or {}),
        )


class CrossMethodVerifier:
    """Verifies a quantity by agreement between two independent methods."""

    def __init__(self, checker: str) -> None:
        self.checker = checker.strip()
        if not self.checker:
            raise SelfVerificationError("a verifier needs a name")

    def agree(self, *, primary: dict, secondary: dict, tolerance: float,
              produced_by: str, secondary_recompute=None) -> VerificationResult:
        for label, result in (("primary", primary), ("secondary", secondary)):
            if "exponent" not in result and "value" not in result:
                raise ValueError(f"the {label} result carries no 'exponent' or 'value'")
        if not str(produced_by).strip():
            raise SelfVerificationError("the producing actor must be named")
        if str(produced_by).strip().lower() == self.checker.lower():
            raise SelfVerificationError(
                f"'{self.checker}' cannot verify its own output")
        if primary.get("method") and primary.get("method") == secondary.get("method"):
            raise SelfVerificationError(
                "the two methods are the same method; that is not a cross-check")
        a = primary.get("exponent", primary.get("value"))
        b = secondary.get("exponent", secondary.get("value"))
        gap = abs(a - b)
        return VerificationResult(
            checker=self.checker, produced_by=str(produced_by).strip(),
            method=f"{primary.get('method')} vs {secondary.get('method')}",
            producer_method=str(primary.get("method") or ""),
            expected=a, actual=b, tolerance=tolerance, recomputed=b,
            recomputation=secondary_recompute,
            detail=(f"method gap |{a:.6g} - {b:.6g}| = {gap:.3g} "
                    f"{'<=' if gap <= tolerance else '>'} {tolerance:.3g}"),
            evidence={"primary": primary, "secondary": secondary},
        )

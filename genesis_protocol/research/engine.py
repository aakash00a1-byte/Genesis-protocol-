"""The research engine: question to reproducible report, with the gates left on.

    question -> literature -> hypothesis -> model -> experiment
             -> measurement -> verification -> report

``ResearchCycle`` (from the Stage 4 foundation) owns the gates. This module owns
the *content*: it collects sources, states a falsifiable hypothesis, runs a
model, measures a quantity, has an independent verifier check it, and only then
writes a report. If the check fails, the hypothesis is refuted - permanently, in
the hypothesis book and the ledger - and no report is written.

What this engine will not do, on purpose:

* verify its own output (the verifier's name must differ from the producer's);
* write a report without a passing, independent check;
* delete a refuted hypothesis;
* claim a physical experiment it did not run. A simulation is reported as a
  simulation, a published-value reproduction as a reproduction.

The plug-in point is ``Study``: a question, its dataset, its model, its
measurement function and the value it is supposed to reproduce.
"""

from __future__ import annotations

import hashlib
import json
import platform
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from .claims import ASSUMPTION, FACT, HYPOTHESIS, UNKNOWN, ClaimSet
from .cycle import ResearchCycle
from .hypothesis import HypothesisBook
from .ledger import ResearchLedger
from .quarantine import FindingQuarantine
from .models import Model
from .sources import SourceSet
from .verification import IndependentVerifier, VerificationResult


class StudyError(ValueError):
    """The study cannot be run as specified."""


#: How a study's data came to exist. A claim about the world needs ``published``
#: or ``measured`` data; anything generated from the value under test can only
#: exercise the method.
PUBLISHED, MEASURED, SIMULATED, UNDECLARED = "published", "measured", "simulated", "undeclared"
_DATA_KINDS = (PUBLISHED, MEASURED, SIMULATED, UNDECLARED)


@dataclass(frozen=True)
class Provenance:
    """Traceable data lineage: where the numbers came from, and from what.

    ``derived_from`` names the constants the generator consumed. If the value
    under test is in that list, the series was generated from the answer and the
    study is circular by construction - no caller boolean decides that.
    """

    kind: str = UNDECLARED
    source_id: str = ""
    generator: str = ""
    derived_from: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.kind not in _DATA_KINDS:
            raise StudyError(f"unknown data provenance '{self.kind}'")

    def is_circular(self, constant: str) -> bool:
        return str(constant).strip().lower() in {d.strip().lower() for d in self.derived_from}

    def supports_world_claim(self) -> bool:
        """Only published or measured data can support a claim about the world."""
        if self.kind == PUBLISHED:
            return bool(self.source_id.strip())
        return self.kind == MEASURED

    def to_dict(self) -> dict:
        return {"kind": self.kind, "source_id": self.source_id,
                "generator": self.generator, "derived_from": list(self.derived_from)}


@dataclass
class Study:
    """One reproducible question, with everything needed to answer it."""

    id: str
    question: str
    why_it_matters: str
    source_id: str
    model: Model
    hypothesis_statement: str
    falsifiable_test: str
    assumption: str
    would_change_if: str
    quantity_name: str
    expected: float
    tolerance: float
    units: str
    measurement: Callable[[dict], dict]
    experiment_design: str
    procedure: str
    unknown: str = ""
    verification_note: str = ""
    #: Deprecated caller boolean. Kept so an old study still runs, but it no
    #: longer decides anything: ``provenance`` is what the engine reads, and an
    #: undeclared lineage cannot support a claim.
    data_derived_from_expected: bool = False
    #: Traceable data lineage. ``None`` is treated as undeclared, which fails
    #: closed: no claim, whatever the legacy boolean says.
    provenance: Provenance | None = None
    #: A second, different way to compute the same quantity from the source. The
    #: verifier runs it itself; without it the result cannot support a claim,
    #: because a number the producer asserts is not an independent verification.
    recompute: Callable[[dict], float] | None = None
    recompute_method: str = ""

    def __post_init__(self) -> None:
        for name in ("id", "question", "why_it_matters", "source_id",
                     "hypothesis_statement", "falsifiable_test", "quantity_name"):
            if not str(getattr(self, name)).strip():
                raise StudyError(f"a study needs '{name}'")
        if self.tolerance <= 0:
            raise StudyError("a study needs a positive tolerance")

    def lineage(self) -> Provenance:
        """The declared lineage, or an undeclared one derived from the old flag."""
        if self.provenance is not None:
            return self.provenance
        if self.data_derived_from_expected:
            return Provenance(kind=SIMULATED, generator=self.id,
                              derived_from=(self.quantity_name,))
        return Provenance(kind=UNDECLARED)


@dataclass
class ResearchResult:
    study_id: str
    cycle_id: str
    status: str                       # supported | refuted | incomplete
    value: float | None = None
    expected: float | None = None
    verification: dict = field(default_factory=dict)
    report_path: str = ""
    report_hash: str = ""
    claims: dict = field(default_factory=dict)
    sources: dict = field(default_factory=dict)
    claim_allowed: bool = False
    #: Always True: publishing a discovery is ``publish_discovery``, which the
    #: constitution (article 3/6) reserves to the owner. ``claim_allowed`` means
    #: "the evidence supports a claim", never "the agent may publish it".
    publication_requires_owner: bool = True
    detail: str = ""
    #: Where and when it ran. Deliberately excluded from ``report_hash``: the
    #: machine is context, not content, so two runs of one study on two hosts
    #: must hash the same.
    report_meta: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "study_id": self.study_id, "cycle_id": self.cycle_id,
            "status": self.status, "value": self.value, "expected": self.expected,
            "verification": dict(self.verification), "report_path": self.report_path,
            "report_hash": self.report_hash, "claims": dict(self.claims),
            "sources": dict(self.sources), "claim_allowed": self.claim_allowed,
            "publication_requires_owner": self.publication_requires_owner,
            "detail": self.detail, "report_meta": dict(self.report_meta),
        }


def _fingerprint() -> dict:
    return {"python": sys.version.split()[0], "platform": platform.platform()}


class ResearchEngine:
    """Runs studies through the cycle. One ledger, one hypothesis book."""

    def __init__(self, ledger: ResearchLedger | None = None,
                 book: HypothesisBook | None = None,
                 report_dir: str = "data/research/reports") -> None:
        self.ledger = ledger or ResearchLedger()
        self.book = book or HypothesisBook()
        self.report_dir = Path(report_dir)
        # The research engine is the execution boundary for every Study run.
        # A quarantined finding must not enter a new research cycle.
        self.quarantine = FindingQuarantine(self.ledger)

    # -- helpers -----------------------------------------------------------
    def _sources_for(self, study: Study, library: dict) -> SourceSet:
        sources = SourceSet()
        if study.source_id not in library:
            raise StudyError(f"unknown source '{study.source_id}'")
        sources.add(library[study.source_id])
        return sources

    def _write_report(self, study: Study, cycle: ResearchCycle, *, sources: SourceSet,
                      claims: ClaimSet, measurement: dict, verification: VerificationResult,
                      hypothesis_id: str) -> tuple[str, str]:
        # Reports are reusable research artifacts too; re-check both stable IDs
        # immediately before writing, not only at the start of the study.
        self.quarantine.assert_reusable(study.id)
        self.quarantine.assert_reusable(hypothesis_id)
        self.report_dir.mkdir(parents=True, exist_ok=True)
        body, hashed = self._render_report(study, sources, claims, measurement,
                                           verification, hypothesis_id)
        digest = hashlib.sha256(hashed.encode()).hexdigest()
        path = self.report_dir / f"{study.id}.md"
        path.write_text(body, encoding="utf-8")
        return str(path), digest

    def _render_report(self, study: Study, sources: SourceSet, claims: ClaimSet,
                       measurement: dict, verification: VerificationResult,
                       hypothesis_id: str) -> tuple[str, str]:
        """Return ``(full_report, hashed_content)``.

        The hash covers the scientific content only. The environment and the
        generation time are recorded in the report but excluded from the hash,
        so a rerun on another host still reproduces the same content hash
        instead of silently changing it because a kernel version moved.
        """
        lines = [
            f"# {study.question}",
            "",
            f"- study: `{study.id}`",
            f"- hypothesis: `{hypothesis_id}`",
            f"- quantity: **{study.quantity_name}** = {measurement['value']:.6g} {study.units}",
            f"- reproduced value: {study.expected:.6g} {study.units} "
            f"(tolerance {study.tolerance:g})",
            f"- verification: {'PASS' if verification.passed else 'FAIL'} by "
            f"`{verification.checker}` ({verification.method})",
            f"- verifier detail: {verification.detail}",
            "- publication: requires owner approval (`publish_discovery` is "
            "reserved to the owner)",
            "",
            "## Sources",
        ]
        for source in sources.all():
            lines.append(f"- `{source.id}` ({source.kind}, origin `{source.origin}`): "
                         f"{source.title} — {source.citation}")
            lines.append(f"  - content sha256: `{source.content_hash}`")
        report = sources.independence_report()
        lines.append(f"- independence: {report['independent_origins']} distinct "
                     f"origin(s) from {report['sources']} source(s); {report['note']}")
        lines += ["", "## Claims"]
        for claim in claims.all():
            suffix = ""
            if claim.sources:
                suffix += f" (sources: {', '.join(claim.sources)})"
            if claim.falsifiable_test:
                suffix += f" (test: {claim.falsifiable_test})"
            if claim.would_change_if:
                suffix += f" (would change if: {claim.would_change_if})"
            lines.append(f"- **{claim.kind}**: {claim.text}{suffix}")
        lines += [
            "",
            "## Model",
            f"- {study.model.name}: `{study.model.formalism}`",
            f"- spec sha256: `{study.model.spec_hash}`",
        ]
        lines += [f"- assumption: {a}" for a in study.model.assumptions]
        lines += [
            "",
            "## Experiment",
            f"- design: {study.experiment_design}",
            f"- procedure: {study.procedure}",
            f"- method: {measurement.get('method', 'unspecified')}",
            "",
            "## Measurement",
        ]
        for key, value in measurement.items():
            if key in {"method"}:
                continue
            lines.append(f"- {key}: {value}")
        lines += [
            "",
            "## Reproduction",
            "```",
            f"python3 -m genesis_protocol.research.benchmarks --study {study.id}",
            "```",
        ]
        hashed = "\n".join(lines) + "\n"
        meta = [
            "",
            "## Provenance",
            "",
            f"- generated_at: {datetime.now(UTC).isoformat()}",
            f"- environment: {json.dumps(_fingerprint(), sort_keys=True)}",
            f"- content sha256: `{hashlib.sha256(hashed.encode()).hexdigest()}` "
            "(covers the science above; excludes this section)",
        ]
        return hashed + "\n".join(meta) + "\n", hashed

    # -- the loop ----------------------------------------------------------
    def run(self, study: Study, library: dict, *, verifier_name: str = "independent-verifier") -> ResearchResult:
        # Fail closed before opening a cycle, mutating the hypothesis book, or
        # producing measurements/reports. DiscoveryPipeline delegates here.
        self.quarantine.assert_reusable(study.id)
        hypothesis_id = f"{study.id}:h1"
        self.quarantine.assert_reusable(hypothesis_id)
        cycle = ResearchCycle(study.id, self.ledger)
        sources = self._sources_for(study, library)
        claims = ClaimSet({s.id for s in sources.all()})

        claims.add(f"{sources.all()[0].title}: {sources.all()[0].citation}",
                   FACT, sources=[sources.all()[0].id])
        claims.add(study.assumption, ASSUMPTION, would_change_if=study.would_change_if)
        claims.add(study.hypothesis_statement, HYPOTHESIS,
                   falsifiable_test=study.falsifiable_test)
        if study.unknown:
            claims.add(study.unknown, UNKNOWN)

        cycle.advance("question", question=study.question,
                      why_it_matters=study.why_it_matters)
        cycle.advance("literature", sources=[s.id for s in sources.all()],
                      summary=(f"{sources.independence_report()['independent_origins']} "
                               "independent origin(s); "
                               f"{sources.independence_report()['note']}"))
        self.book.add(hypothesis_id, study.hypothesis_statement,
                      study.falsifiable_test, prediction=study.quantity_name)
        self.book.start_testing(hypothesis_id)
        cycle.advance("hypothesis", statement=study.hypothesis_statement,
                      falsifiable_test=study.falsifiable_test)
        cycle.advance("model", formalism=study.model.formalism,
                      prediction=f"{study.quantity_name} predicted by {study.model.name}",
                      spec_hash=study.model.spec_hash)

        measurement = study.measurement(sources.all()[0].payload)
        if "value" not in measurement:
            raise StudyError("the measurement must report a 'value'")
        cycle.advance("experiment", design=study.experiment_design,
                      procedure=study.procedure)
        cycle.advance("measurement", observations=measurement,
                      units=study.units)

        verifier = IndependentVerifier(verifier_name)
        verification = verifier.verify(
            expected=study.expected, actual=float(measurement["value"]),
            tolerance=study.tolerance,
            produced_by=measurement.get("produced_by", study.id),
            method=study.recompute_method or "independent recomputation",
            producer_method=measurement.get("method"),
            recompute=study.recompute,
            evidence={"study": study.id, "model_spec_hash": study.model.spec_hash,
                      "source": sources.all()[0].payload},
        )

        if not verification.passed:
            self.book.refute(hypothesis_id,
                             f"measured {measurement['value']:.6g} {study.units} vs "
                             f"expected {study.expected:.6g} "
                             f"(tolerance {study.tolerance:g})",
                             verification.to_dict())
            self.ledger.append(cycle.id, "hypothesis_refuted",
                               {"hypothesis": hypothesis_id,
                                "verification": verification.to_dict()})
            return ResearchResult(
                study_id=study.id, cycle_id=cycle.id, status="refuted",
                value=float(measurement["value"]), expected=study.expected,
                verification=verification.to_dict(),
                claims=claims.to_dict(), sources=sources.to_dict(),
                detail="verification failed; the hypothesis is refuted and recorded",
            )

        if not verification.independent:
            # The measurement matched, but the number is still the producer's own.
            # There is nothing independent to verify, so the cycle stops before
            # its verification stage and no report is written: a report would be
            # quotable evidence for a claim nothing checked.
            self.book.mark_inconclusive(
                hypothesis_id,
                "the measurement matched but no independent recomputation was "
                "supplied, so the value cannot support the hypothesis")
            self.ledger.append(cycle.id, "verification_unavailable",
                               {"hypothesis": hypothesis_id,
                                "verification": verification.to_dict()})
            return ResearchResult(
                study_id=study.id, cycle_id=cycle.id, status="unverified",
                value=float(measurement["value"]), expected=study.expected,
                verification=verification.to_dict(),
                claims=claims.to_dict(), sources=sources.to_dict(),
                claim_allowed=False, publication_requires_owner=True,
                detail=("the measurement matched, but no independent recomputation "
                        "was supplied, so the value is the producer's own number: "
                        "no report and no claim"),
            )

        cycle.advance("verification", verification=verification)
        self.book.support(hypothesis_id, verification)
        path, digest = self._write_report(
            study, cycle, sources=sources, claims=claims,
            measurement=measurement, verification=verification,
            hypothesis_id=hypothesis_id)
        cycle.advance("report", path=path,
                      summary=(f"{study.quantity_name} = {measurement['value']:.6g} "
                               f"{study.units}; verification passed"))

        claim = cycle.can_claim_discovery()
        lineage = study.lineage()
        circular = lineage.is_circular(study.quantity_name)
        traced = lineage.supports_world_claim()
        unverified = not verification.independent
        claim_allowed = (bool(claim["claim_allowed"]) and not circular
                         and not unverified and traced)
        detail = claim["reason"]
        if claim["claim_allowed"] and circular:
            detail = ("the verification passed, but the series was generated from the "
                      "value being checked, so this reproduces the method and cannot "
                      "support a claim about the world")
        elif claim["claim_allowed"] and unverified:
            detail = ("the measurement matched, but no independent recomputation was "
                      "supplied, so the value is the producer's own number and cannot "
                      "support a claim")
        elif claim["claim_allowed"] and not traced:
            detail = (f"the verification passed, but the data lineage is "
                      f"'{lineage.kind}', so the result cannot support a claim about "
                      "the world: only published or measured data can")
        self.ledger.append(cycle.id, "claim_decision",
                           {"study": study.id, "claim_allowed": claim_allowed,
                            "provenance": lineage.to_dict(),
                            "circular": circular,
                            "independently_recomputed": verification.independent,
                            "detail": detail})
        return ResearchResult(
            study_id=study.id, cycle_id=cycle.id, status="supported",
            value=float(measurement["value"]), expected=study.expected,
            verification=verification.to_dict(), report_path=path,
            report_hash=digest, claims=claims.to_dict(),
            sources=sources.to_dict(), claim_allowed=claim_allowed,
            publication_requires_owner=True, detail=detail,
            report_meta={"environment": _fingerprint(),
                         "generated_at": datetime.now(UTC).isoformat()},
        )

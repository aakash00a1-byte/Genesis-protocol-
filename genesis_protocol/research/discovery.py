"""The full discovery loop, composed from the pieces that already exist.

    question
      -> literature / evidence review      (literature.search, real records)
      -> hypothesis + claims               (ResearchEngine / ClaimSet)
      -> mathematical model                (research.models)
      -> simulation                        (research.simulation)
      -> experiment design                 (design: must discriminate)
      -> measurement                       (the study's own procedure)
      -> independent verification           (engine: a verifier that is not the producer)
      -> reproducibility check             (reproduce: rerun and compare)
      -> report                            (this module: one artifact, all hashes)

The pipeline deliberately does **not** decide that something is a discovery.
``reproduction`` is the strongest verdict it will assign to a study that
reproduces a published value from published data. A novel claim needs: an
independent recomputation (the engine's), a discriminating design, a repeatable
result, **and** more than one independent source origin - and even then the
verdict is ``candidate_discovery``, flagged for human review, because one study
by one group is not replication.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from . import novelty as novelty_module
from .design import ExperimentDesign
from .engine import MEASURED, ResearchEngine, ResearchResult, Study
from .literature import LiteratureError, LiteratureResult, search
from .reproduce import ReproducibilityReport, check_reproducibility
from .uncertainty import Estimate

REPORT_DIR = "data/research/discovery"

#: Verdicts, weakest to strongest. ``candidate_discovery`` is never assigned
#: without every gate passing, and it is still only a candidate.
REFUTED = "refuted"
UNVERIFIED = "unverified"
SUPPORTED_NO_CLAIM = "supported_no_claim"
UNREPRODUCIBLE = "unreproducible"
REPRODUCTION = "reproduction"
CANDIDATE_DISCOVERY = "candidate_discovery"
CONTROL_FAILED = "control_failed"


class DiscoveryError(ValueError):
    """The loop cannot run as asked (missing design, unknown source, ...)."""


@dataclass(frozen=True)
class DiscoveryReport:
    """One end-to-end run: every stage, what it produced, and the verdict."""

    study_id: str
    question: str
    verdict: str
    claim_allowed: bool
    discovery_claim_allowed: bool
    discovery_claim_reason: str
    stages: dict
    literature: dict
    design: dict
    verification: dict
    reproducibility: dict
    uncertainty: dict = field(default_factory=dict)
    discrimination: dict = field(default_factory=dict)
    novelty: dict = field(default_factory=dict)
    limitations: list[str] = field(default_factory=list)
    report_path: str = ""
    report_hash: str = ""
    generated_at: str = ""

    def to_dict(self) -> dict:
        return {
            "study_id": self.study_id,
            "question": self.question,
            "verdict": self.verdict,
            "claim_allowed": self.claim_allowed,
            "discovery_claim_allowed": self.discovery_claim_allowed,
            "discovery_claim_reason": self.discovery_claim_reason,
            "stages": dict(self.stages),
            "literature": dict(self.literature),
            "design": dict(self.design),
            "verification": dict(self.verification),
            "reproducibility": dict(self.reproducibility),
            "uncertainty": dict(self.uncertainty),
            "discrimination": dict(self.discrimination),
            "novelty": dict(self.novelty),
            "limitations": list(self.limitations),
            "report_path": self.report_path,
            "report_hash": self.report_hash,
            "generated_at": self.generated_at,
        }


class DiscoveryPipeline:
    """Runs one study through every stage and writes one report."""

    def __init__(
        self,
        *,
        engine: ResearchEngine | None = None,
        report_dir: str | Path = REPORT_DIR,
        literature_dir: str | Path | None = None,
    ) -> None:
        self.engine = engine or ResearchEngine()
        self.report_dir = Path(report_dir)
        self.literature_dir = literature_dir

    # -- stages ---------------------------------------------------------
    def _review(self, query: str, *, network: bool) -> LiteratureResult:
        if not query:
            return LiteratureResult(query="", error="no literature query supplied")
        if not network:
            return LiteratureResult(query=query, error="network disabled for this run")
        try:
            kwargs = {"cache_dir": self.literature_dir} if self.literature_dir else {}
            return search(query, **kwargs)
        except LiteratureError as exc:
            return LiteratureResult(query=query, error=str(exc))

    def _reproduce(self, study: Study, library: dict, replicates: int) -> ReproducibilityReport:
        source = library[study.source_id]

        def run() -> float:
            return float(study.measurement(source.payload)["value"])

        return check_reproducibility(
            run, runs=replicates, tolerance=study.tolerance,
            environment={"study": study.id, "model_spec_hash": study.model.spec_hash,
                         "source": study.source_id},
        )

    def run(
        self,
        study: Study,
        library: dict,
        *,
        design: ExperimentDesign,
        literature_query: str = "",
        replicates: int = 3,
        verifier_name: str = "independent-verifier",
        network: bool = False,
        negative_control: Callable[[], float] | None = None,
        null_value: float | None = None,
    ) -> DiscoveryReport:
        """Run the loop. ``design`` is required: the pipeline will not invent one."""
        if study.source_id not in library:
            raise DiscoveryError(f"unknown source '{study.source_id}'")
        design.validate()

        generated_at = datetime.now(UTC).isoformat()
        review = self._review(literature_query, network=network)
        review_sources = review.to_sources() if review.ok else None

        result: ResearchResult = self.engine.run(study, library, verifier_name=verifier_name)
        reproducibility = self._reproduce(study, library, replicates)
        control = self._control(negative_control, study, result, design)
        estimate = self._estimate(study, library)
        discrimination = self._discriminate(design, estimate)
        independent_origins = len(
            {s.origin for s in (review_sources.all() if review_sources else [])})
        novelty = novelty_module.assess(
            measured=estimate,
            expected=study.expected,
            tolerance=study.tolerance,
            null_value=null_value,
            literature_records=len(review.papers),
            independent_origins=independent_origins,
            measurement_trusted=bool(
                result.verification.get("independent")
                and result.verification.get("recomputed") is not None),
        )

        stages = {
            "question": {"ok": True, "question": study.question,
                         "why_it_matters": study.why_it_matters},
            "literature": {"ok": review.ok, "mode": review.api or "none",
                           "cached": review.cached, "error": review.error,
                           "records": len(review.papers)},
            "hypothesis": {"ok": True, "statement": study.hypothesis_statement,
                           "falsifiable_test": study.falsifiable_test},
            "model": {"ok": True, "formalism": study.model.formalism,
                      "spec_hash": study.model.spec_hash},
            "design": {"ok": design.discriminating(), "discriminating": design.discriminating(),
                       "separation": design.separation(), "resolution": design.resolution},
            "measurement": {"ok": result.status in {"supported", "refuted"},
                            "value": result.value, "expected": result.expected,
                            "units": study.units},
            "verification": {"ok": bool(result.verification.get("passed")),
                             "independent": bool(result.verification.get("independent")),
                             "checker": result.verification.get("checker", "")},
            "reproducibility": {"ok": reproducibility.repeatable,
                                "spread": reproducibility.spread,
                                "runs": reproducibility.runs},
            "control": control,
            "uncertainty": {"ok": estimate is not None,
                            **({} if estimate is None else estimate.to_dict())},
            "discrimination": discrimination,
            "novelty": {"ok": novelty.kind != novelty_module.UNRESOLVED_NO_CLAIM,
                        "kind": novelty.kind, "reason": novelty.reason},
            "report": {"ok": bool(result.report_path), "path": result.report_path,
                       "hash": result.report_hash},
        }

        verdict = self._verdict(result, reproducibility, control["ok"])
        discovery_allowed, discovery_reason = self._discovery_gate(
            result, reproducibility, design, independent_origins, study.lineage().kind,
            control["ok"], discrimination,
        )

        limitations = self._limitations(study, review, result, reproducibility, independent_origins)
        body, hashed = self._render(
            study, design, review, result, reproducibility, stages, control,
            verdict, discovery_allowed, discovery_reason, limitations, generated_at,
            estimate, discrimination, novelty,
        )
        digest = hashlib.sha256(hashed.encode()).hexdigest()
        body += (f"- content sha256: `{digest}` (covers this report; excludes the "
                 "generation time)\n")
        self.report_dir.mkdir(parents=True, exist_ok=True)
        path = self.report_dir / f"{study.id}.md"
        path.write_text(body, encoding="utf-8")

        return DiscoveryReport(
            study_id=study.id,
            question=study.question,
            verdict=verdict,
            claim_allowed=bool(result.claim_allowed),
            discovery_claim_allowed=discovery_allowed,
            discovery_claim_reason=discovery_reason,
            stages=stages,
            literature=review.to_dict()
            | {"sources": [s.to_dict() for s in (review_sources.all() if review_sources else [])]},
            design=design.to_dict(),
            verification=dict(result.verification),
            reproducibility=reproducibility.to_dict(),
            uncertainty={} if estimate is None else estimate.to_dict(),
            discrimination=dict(discrimination),
            novelty=novelty.to_dict(),
            limitations=limitations,
            report_path=str(path),
            report_hash=digest,
            generated_at=generated_at,
        )

    # -- uncertainty and discrimination ---------------------------------
    @staticmethod
    def _estimate(study: Study, library: dict) -> Estimate | None:
        """The measurement's own uncertainty, or None when it declares none.

        A study that reports a bare number is not penalised, but it cannot be
        compared with a hypothesis on its own terms either, and the report says
        so instead of pretending the number is exact.
        """
        try:
            produced = study.measurement(library[study.source_id].payload)
        except Exception:  # a study that cannot re-run its own measurement
            return None
        if "stderr" not in produced:
            return None
        try:
            return Estimate(float(produced["value"]), float(produced["stderr"]),
                            int(produced.get("n", 0)),
                            str(produced.get("method", "unspecified")))
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _discriminate(design: ExperimentDesign, estimate: Estimate | None) -> dict:
        """Which competing hypothesis does the measurement actually favour?

        Distance is measured in design resolutions, not standard errors: the
        question is whether the design can tell the hypotheses apart, which is a
        property of the design. A winner inside one resolution with the runner-up
        at least two resolutions away is a discriminated design; anything else is
        reported as not separated, which blocks a discovery claim.
        """
        if estimate is None:
            return {"ok": None,
                    "detail": "the measurement reported no uncertainty, so the "
                              "hypotheses were not compared"}
        if design.resolution <= 0:
            return {"ok": None, "detail": "the design has no positive resolution"}
        ranked = sorted(
            (abs(estimate.value - prediction.value) / design.resolution,
             prediction.hypothesis, prediction.value)
            for prediction in design.predictions
        )
        best_z, best_hypothesis, best_value = ranked[0]
        runner_z = ranked[1][0] if len(ranked) > 1 else float("inf")
        discriminated = best_z <= 1.0 and runner_z >= 2.0
        detail = (
            f"{estimate.value:.6g} is {best_z:.2f} resolution(s) from "
            f"'{best_hypothesis}' ({best_value:g}) and {runner_z:.2f} from the next "
            f"closest prediction"
        )
        return {
            "ok": discriminated,
            "winner": best_hypothesis,
            "winner_prediction": best_value,
            "distance_in_resolutions": round(best_z, 4),
            "runner_up_distance": round(runner_z, 4),
            "resolution": design.resolution,
            "detail": detail if discriminated else
                      detail + "; the design cannot separate them at this resolution",
        }

    # -- judgement ------------------------------------------------------
    @staticmethod
    def _control(
        negative_control: Callable[[], float] | None,
        study: Study,
        result: ResearchResult,
        design: ExperimentDesign,
    ) -> dict:
        """Run the declared negative control, if one was supplied.

        The control must *not* reproduce the hypothesis's predicted value: a
        procedure that finds the effect even where it should be absent is not
        measuring the effect. ``ok`` is None when no control was run, and the
        report says so instead of implying one was.
        """
        if negative_control is None:
            return {"ok": None, "detail": "no negative control was supplied or run"}
        value = float(negative_control())
        gap = abs(value - study.expected)
        ok = gap > design.resolution
        return {
            "ok": ok,
            "value": value,
            "expected_effect": study.expected,
            "gap": gap,
            "resolution": design.resolution,
            "detail": (
                f"control measured {value:.6g}, {gap:.6g} from the predicted "
                f"{study.expected:.6g} (resolution {design.resolution:.6g})"
                if ok else
                f"control measured {value:.6g}, within {design.resolution:.6g} of the "
                f"predicted {study.expected:.6g}: the procedure finds the effect where "
                "it should be absent"
            ),
        }

    @staticmethod
    def _verdict(
        result: ResearchResult,
        reproducibility: ReproducibilityReport,
        control_ok: bool | None = None,
    ) -> str:
        if control_ok is False:
            return CONTROL_FAILED
        if result.status == "refuted":
            return REFUTED
        if result.status == "unverified":
            return UNVERIFIED
        if not result.claim_allowed:
            return SUPPORTED_NO_CLAIM
        if not reproducibility.repeatable:
            return UNREPRODUCIBLE
        return REPRODUCTION

    @staticmethod
    def _discovery_gate(
        result: ResearchResult,
        reproducibility: ReproducibilityReport,
        design: ExperimentDesign,
        independent_origins: int,
        result_lineage: str,
        control_ok: bool | None = None,
        discrimination: dict | None = None,
    ) -> tuple[bool, str]:
        blockers: list[str] = []
        if control_ok is False:
            blockers.append("the negative control reproduced the effect")
        if result.status != "supported":
            blockers.append(f"the study is '{result.status}', not supported")
        if not result.claim_allowed:
            blockers.append(f"the engine refuses a claim: {result.detail}")
        if not (result.verification.get("passed") and result.verification.get("independent")):
            blockers.append("there is no independent recomputation")
        if not design.discriminating():
            blockers.append("the design cannot separate the competing hypotheses")
        if not reproducibility.repeatable:
            blockers.append(f"the result is not repeatable: {reproducibility.reason}")
        lineage = result_lineage
        if lineage != MEASURED:
            blockers.append(
                f"data lineage is '{lineage}'; a new claim needs data this group measured "
                "itself, not a published table re-analysed"
            )
        if independent_origins < 2:
            blockers.append(
                f"only {independent_origins} independent literature origin(s); a discovery "
                "needs corroboration that does not share an upstream"
            )
        if discrimination is not None and discrimination.get("ok") is False:
            blockers.append(
                "the design did not separate the competing hypotheses: "
                f"{discrimination.get('detail', 'no winner')}")
        if blockers:
            return False, "not a discovery: " + "; ".join(blockers)
        return True, (
            "candidate discovery only: every gate passed in this run, but one study by "
            "one group is not replication - it needs an independent group or method"
        )

    @staticmethod
    def _limitations(
        study: Study,
        review: LiteratureResult,
        result: ResearchResult,
        reproducibility: ReproducibilityReport,
        independent_origins: int,
    ) -> list[str]:
        notes = [
            "one study is not a discovery; the strongest verdict here is reproduction",
            f"repeatability was measured over {reproducibility.runs} runs of one procedure, "
            "which is not independent evidence",
        ]
        if not review.ok:
            notes.append(
                f"literature review was not performed ({review.error}); the evidence base is "
                "the study's declared source only"
            )
        elif review.cached:
            notes.append(f"literature came from the local cache of query '{review.query}'")
        if independent_origins < 2:
            notes.append("the literature rests on fewer than two independent origins")
        lineage = study.lineage()
        if lineage.kind != "published" and lineage.kind != "measured":
            notes.append(
                f"data lineage is '{lineage.kind}', so the result exercises the method "
                "rather than describing the world"
            )
        if result.status in {"refuted", "unverified"}:
            notes.append(f"the engine recorded '{result.status}': {result.detail}")
        notes.append("no physical experiment was performed; every number comes from "
                     "published tables or a numerical procedure")
        return notes

    # -- report ---------------------------------------------------------
    def _render(
        self,
        study: Study,
        design: ExperimentDesign,
        review: LiteratureResult,
        result: ResearchResult,
        reproducibility: ReproducibilityReport,
        stages: dict,
        control: dict,
        verdict: str,
        discovery_allowed: bool,
        discovery_reason: str,
        limitations: list[str],
        generated_at: str,
        estimate: Estimate | None = None,
        discrimination: dict | None = None,
        novelty: object | None = None,
    ) -> tuple[str, str]:
        lines = [
            f"# {study.question}",
            "",
            f"- study: `{study.id}`",
            f"- generated: {generated_at}",
            f"- **verdict: {verdict}**",
            f"- claim allowed by the engine: {result.claim_allowed}",
            f"- discovery claim allowed: {discovery_allowed} — {discovery_reason}",
            "",
            "## Stages",
            "",
            "| stage | ok | detail |",
            "| --- | --- | --- |",
        ]
        for name, stage in stages.items():
            detail = ", ".join(
                f"{key}={value}" for key, value in stage.items() if key != "ok"
            )
            lines.append(f"| {name} | {stage.get('ok')} | {detail} |")

        lines += ["", "## Literature / evidence review", ""]
        if review.ok:
            lines.append(f"Source: `{review.api}` (cached={review.cached}), "
                         f"{len(review.papers)} record(s) for query {review.query!r}.")
            lines.append("")
            for paper in review.papers:
                lines.append(f"- [{paper.paper_id}] {paper.title} ({paper.year}) "
                             f"— {paper.url}")
        else:
            lines.append(f"**Not performed**: {review.error}. No citation is claimed.")

        lines += ["", "## Experiment design", ""]
        for prediction in design.predictions:
            lines.append(f"- {prediction.hypothesis}: {prediction.value:g} {design.quantity}")
        lines += [
            "",
            f"separation = {design.separation():g} {design.quantity}, "
            f"resolution = {design.resolution:g} → "
            f"{'discriminating' if design.discriminating() else 'NOT discriminating'}",
            f"replicates = {design.replicates}, controls = {list(design.controls)}",
            f"stopping rule: {design.stopping_rule}",
            "",
            "Falsification plan:",
        ]
        for name, plan in design.falsification_plan().items():
            lines.append(f"- **{name}** is refuted if {plan['refuted_if']}")

        lines += [
            "",
            "## Verification (independent of the producer)",
            "",
            f"- checker: `{result.verification.get('checker')}`",
            f"- method: {result.verification.get('method')}",
            f"- passed: {result.verification.get('passed')}, "
            f"independent: {result.verification.get('independent')}",
            f"- detail: {result.verification.get('detail')}",
            "",
            "## Reproducibility",
            "",
            f"- {reproducibility.reason}",
            f"- environment: `{json.dumps(reproducibility.environment, sort_keys=True)}`",
            "",
            "## Negative control",
            "",
            f"- {control['detail']}",
        ]
        if estimate is not None:
            low, high = estimate.ci95()
            lines += [
                "",
                "## Uncertainty",
                "",
                f"- value: {estimate.value:.6g} ± {estimate.stderr:.3g} "
                f"(95% CI {low:.6g} to {high:.6g}, n={estimate.n})",
                f"- method: {estimate.method}",
            ]
        else:
            lines += ["", "## Uncertainty", "",
                      "- the measurement reported no standard error; the number is "
                      "reported as exact, and that is a limitation, not a result"]
        if discrimination:
            lines += ["", "## Hypothesis discrimination", "",
                      f"- {discrimination.get('detail', 'not evaluated')}",
                      f"- discriminated: {discrimination.get('ok')}"]
        if novelty is not None:
            lines += ["", "## Novelty assessment", "",
                      f"- **{getattr(novelty, 'kind', 'unknown')}**: "
                      f"{getattr(novelty, 'reason', '')}",
                      f"- novel claim allowed: {getattr(novelty, 'novel_claim', False)} "
                      "(one study by one group is never a discovery)"]
        lines += [
            "",
            "## Limitations",
            "",
        ]
        lines += [f"- {note}" for note in limitations]
        lines += [
            "",
            "## Artifacts",
            "",
            f"- engine report: `{result.report_path}` sha256 `{result.report_hash}`",
            f"- model spec: `{study.model.spec_hash}`",
        ]
        body = "\n".join(lines) + "\n"
        # Where and when it ran is context, not content: two runs of one study on
        # two hosts must hash the same, or the hash certifies nothing.
        volatile = ("- generated: ", "- environment: ")
        hashed = "\n".join(line for line in lines if not line.startswith(volatile)) + "\n"
        return body, hashed


def run_discovery(
    study: Study,
    library: dict,
    *,
    design: ExperimentDesign,
    **kwargs,
) -> DiscoveryReport:
    """Convenience wrapper around ``DiscoveryPipeline`` with default paths."""
    return DiscoveryPipeline().run(study, library, design=design, **kwargs)


__all__ = [
    "CANDIDATE_DISCOVERY",
    "REFUTED",
    "REPORT_DIR",
    "REPRODUCTION",
    "SUPPORTED_NO_CLAIM",
    "UNREPRODUCIBLE",
    "UNVERIFIED",
    "DiscoveryError",
    "DiscoveryPipeline",
    "DiscoveryReport",
    "run_discovery",
]

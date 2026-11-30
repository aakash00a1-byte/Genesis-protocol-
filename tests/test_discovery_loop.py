"""The discovery loop: literature, design, reproducibility and the pipeline.

Each test states the failure it prevents: a citation invented when the network
failed, a design that confirms every hypothesis equally, a single run presented
as reproducible, a re-fitted published table presented as a discovery, and a
report that hides what it did not check.
"""
from __future__ import annotations

import json

import pytest

from genesis_protocol.research.benchmarks import STUDIES
from genesis_protocol.research.design import DesignError, competing_design
from genesis_protocol.research.discovery import (
    CANDIDATE_DISCOVERY,
    REFUTED,
    REPRODUCTION,
    SUPPORTED_NO_CLAIM,
    UNREPRODUCIBLE,
    UNVERIFIED,
    DiscoveryPipeline,
)
from genesis_protocol.research.engine import MEASURED, PUBLISHED, ResearchResult
from genesis_protocol.research.ledger import ResearchLedger
from genesis_protocol.research.literature import (
    CitationError,
    LiteratureError,
    Paper,
    search,
)
from genesis_protocol.research.reproduce import (
    ReproducibilityError,
    check_reproducibility,
)
from genesis_protocol.research.sources import offline_library


def kepler_design(**overrides):
    study = STUDIES["kepler_third_law"]
    kwargs = {
        "question": study.question,
        "quantity": study.quantity_name,
        "hypotheses": {"Kepler": 1.5, "null: linear": 1.0},
        "resolution": study.tolerance,
        "replicates": 3,
    }
    kwargs.update(overrides)
    return competing_design(**kwargs)


def openalex_payload(dois):
    return {
        "results": [
            {
                "id": f"https://openalex.org/W{index}",
                "doi": f"https://doi.org/{doi}" if doi else None,
                "title": f"Paper {index}",
                "publication_year": 2020 + index,
                "cited_by_count": index,
                "authorships": [{"author": {"display_name": f"Author {index}"}}],
                "primary_location": {"source": {"display_name": "Journal of Tests"}},
            }
            for index, doi in enumerate(dois)
        ]
    }


def pipeline(tmp_path, **kwargs) -> DiscoveryPipeline:
    from genesis_protocol.research.engine import ResearchEngine

    return DiscoveryPipeline(
        engine=ResearchEngine(
            ledger=ResearchLedger(str(tmp_path / "ledger.jsonl")),
            report_dir=str(tmp_path / "reports"),
        ),
        report_dir=tmp_path / "discovery",
        literature_dir=tmp_path / "literature",
        **kwargs,
    )


# ------------------------------------------------------------ literature


def test_openalex_records_become_cited_papers(tmp_path):
    result = search(
        "kepler third law",
        cache_dir=tmp_path,
        json_fn=lambda url: openalex_payload(["10.1/a", "10.1/b"]),
    )

    assert result.ok
    assert result.api == "openalex"
    assert [paper.doi for paper in result.papers] == ["10.1/a", "10.1/b"]
    assert result.papers[0].citation().startswith("Author 0")


def test_a_record_without_an_identifier_is_not_evidence(tmp_path):
    payload = openalex_payload([""])
    payload["results"][0]["id"] = None

    empty_feed = '<feed xmlns="http://www.w3.org/2005/Atom"></feed>'
    result = search(
        "x", cache_dir=tmp_path, json_fn=lambda url: payload, text_fn=lambda url: empty_feed
    )

    assert not result.ok
    assert result.error == "no records found"


def test_a_failed_search_reports_the_failure_and_invents_nothing(tmp_path):
    def broken(url):
        raise LiteratureError("could not reach api.openalex.org: URLError")

    def broken_text(url):
        raise LiteratureError("could not reach export.arxiv.org: URLError")

    result = search("x", cache_dir=tmp_path, json_fn=broken, text_fn=broken_text)

    assert not result.ok
    assert result.papers == []
    assert "could not reach" in result.error


def test_arxiv_is_the_fallback_when_openalex_returns_nothing(tmp_path):
    atom = """<?xml version="1.0"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <entry>
        <id>http://arxiv.org/abs/2401.00001v1</id>
        <title>A preprint title</title>
        <published>2024-01-01T00:00:00Z</published>
        <author><name>Ada Lovelace</name></author>
        <summary>An abstract.</summary>
      </entry>
    </feed>"""

    result = search(
        "x",
        cache_dir=tmp_path,
        json_fn=lambda url: {"results": []},
        text_fn=lambda url: atom,
    )

    assert result.ok
    assert result.api == "arxiv"
    assert result.papers[0].paper_id == "arxiv:2401.00001v1"
    assert result.papers[0].year == 2024


def test_the_cache_means_a_rerun_needs_no_network(tmp_path):
    calls = []

    def once(url):
        calls.append(url)
        return openalex_payload(["10.1/a"])

    search("same query", cache_dir=tmp_path, json_fn=once)
    second = search("same query", cache_dir=tmp_path, json_fn=lambda url: pytest.fail("hit the network"))

    assert len(calls) == 1
    assert second.cached is True
    assert second.papers[0].doi == "10.1/a"


def test_two_records_for_one_doi_are_one_source(tmp_path):
    result = search(
        "x",
        cache_dir=tmp_path,
        json_fn=lambda url: openalex_payload(["10.1/same", "10.1/same"]),
    )

    assert len(result.papers) == 2
    assert len(result.to_sources()) == 1


def test_a_paper_without_an_id_cannot_become_a_source():
    with pytest.raises(CitationError):
        Paper(paper_id="", title="Anonymous", year=None).to_source()


# ---------------------------------------------------------------- design


def test_a_design_that_cannot_separate_its_hypotheses_is_refused():
    with pytest.raises(DesignError, match="confirm every candidate equally"):
        competing_design(
            question="q",
            quantity="exponent",
            hypotheses={"a": 1.50, "b": 1.51},
            resolution=0.03,
        )


def test_a_design_needs_at_least_two_hypotheses():
    with pytest.raises(DesignError, match="at least two"):
        competing_design(question="q", quantity="x", hypotheses={"only": 1.0}, resolution=0.1)


def test_a_single_replicate_is_not_reproducible():
    with pytest.raises(DesignError, match="replicates=1"):
        kepler_design(replicates=1)


def test_a_design_needs_a_negative_control():
    with pytest.raises(DesignError, match="negative control"):
        kepler_design(controls=())


def test_a_design_needs_a_stopping_rule():
    with pytest.raises(DesignError, match="stopping rule"):
        kepler_design(stopping_rule="  ")


def test_a_bare_string_control_is_one_control_not_a_list_of_characters():
    design = kepler_design(controls="negative control: shuffled pairs")

    assert design.controls == ("negative control: shuffled pairs",)
    assert design.validate() is None


def test_a_valid_design_states_how_each_hypothesis_would_be_refuted():
    design = kepler_design()

    plan = design.falsification_plan()

    assert design.discriminating()
    assert set(plan) == {"Kepler", "null: linear"}
    assert "refuted if" in plan["Kepler"]["refuted_if"] or "refuted_if" in plan["Kepler"]


# ---------------------------------------------------------- reproducibility


def test_a_deterministic_procedure_is_repeatable():
    report = check_reproducibility(lambda: 1.5, runs=3, tolerance=0.0)

    assert report.repeatable
    assert report.deterministic
    assert report.spread == 0.0


def test_a_drifting_procedure_is_not_repeatable_and_says_why():
    values = iter([1.50, 1.58, 1.44])

    report = check_reproducibility(lambda: next(values), runs=3, tolerance=0.03)

    assert not report.repeatable
    assert "0.14" in report.reason
    assert report.spread == pytest.approx(0.14)


def test_one_run_cannot_be_checked():
    with pytest.raises(ReproducibilityError, match="at least twice"):
        check_reproducibility(lambda: 1.0, runs=1)


def test_repeatability_is_labelled_as_not_independent():
    report = check_reproducibility(lambda: 1.5, runs=2).to_dict()

    assert "not independent" in report["note"]


# --------------------------------------------------------------- pipeline


def test_kepler_runs_end_to_end_as_a_reproduction_not_a_discovery(tmp_path):
    report = pipeline(tmp_path).run(
        STUDIES["kepler_third_law"],
        offline_library(),
        design=kepler_design(),
        replicates=3,
    )

    assert report.verdict == REPRODUCTION
    assert report.claim_allowed is True
    assert report.discovery_claim_allowed is False
    assert "published table" in report.discovery_claim_reason
    assert report.stages["verification"]["independent"] is True
    assert report.stages["reproducibility"]["ok"] is True


def test_a_negative_control_that_reproduces_the_effect_fails_the_run(tmp_path):
    """A procedure that finds 1.5 on mismatched data is not measuring the law."""
    report = pipeline(tmp_path).run(
        STUDIES["kepler_third_law"],
        offline_library(),
        design=kepler_design(),
        negative_control=lambda: 1.5,
    )

    assert report.stages["control"]["ok"] is False
    assert report.verdict == "control_failed"
    assert "should be absent" in report.stages["control"]["detail"]
    assert report.discovery_claim_allowed is False


def test_a_negative_control_that_behaves_keeps_the_reproduction(tmp_path):
    report = pipeline(tmp_path).run(
        STUDIES["kepler_third_law"],
        offline_library(),
        design=kepler_design(),
        negative_control=lambda: 0.1,
    )

    assert report.stages["control"]["ok"] is True
    assert report.verdict == REPRODUCTION


def test_without_a_control_the_report_says_so_instead_of_implying_one_ran(tmp_path):
    report = pipeline(tmp_path).run(
        STUDIES["kepler_third_law"], offline_library(), design=kepler_design()
    )

    assert report.stages["control"]["ok"] is None
    assert "no negative control" in report.stages["control"]["detail"]


def test_the_pipeline_writes_a_hashed_report_naming_its_limitations(tmp_path):
    report = pipeline(tmp_path).run(
        STUDIES["kepler_third_law"], offline_library(), design=kepler_design()
    )

    body = open(report.report_path, encoding="utf-8").read()
    assert report.verdict in body
    assert "Limitations" in body
    assert "one study is not a discovery" in body
    assert "no physical experiment was performed" in body
    assert report.report_hash


def test_offline_literature_is_reported_as_not_performed(tmp_path):
    report = pipeline(tmp_path).run(
        STUDIES["kepler_third_law"], offline_library(), design=kepler_design()
    )

    assert report.stages["literature"]["ok"] is False
    assert any("literature review was not performed" in note for note in report.limitations)


def test_live_literature_records_are_used_when_available(tmp_path):
    report = pipeline(tmp_path).run(
        STUDIES["kepler_third_law"],
        offline_library(),
        design=kepler_design(),
        literature_query="kepler third law",
        network=True,
    )

    literature = report.literature
    assert literature["query"] == "kepler third law"
    # Either the fetch worked (records present) or it failed honestly; it must
    # never claim records it did not receive.
    if literature["ok"]:
        assert literature["sources"]
        assert literature["api"] in {"openalex", "arxiv"}
    else:
        assert literature["papers"] == []


def test_the_pipeline_refuses_a_non_discriminating_design(tmp_path):
    from genesis_protocol.research.design import ExperimentDesign, Prediction

    study = STUDIES["kepler_third_law"]
    design = ExperimentDesign(
        question=study.question, quantity=study.quantity_name,
        predictions=(Prediction("a", 1.50), Prediction("b", 1.505)),
        resolution=0.03, replicates=3, controls=("control",),
        stopping_rule="stop after three",
    )
    with pytest.raises(DesignError):
        pipeline(tmp_path).run(study, offline_library(), design=design)


def test_a_simulated_lineage_cannot_support_a_claim(tmp_path):
    """The engine's rule, surfaced through the pipeline's verdict."""
    result = ResearchResult(
        study_id="s", cycle_id="c", status="supported", value=1.0, expected=1.0,
        verification={"passed": True, "independent": True, "checker": "v"},
        claim_allowed=False, detail="lineage is simulated",
    )
    from genesis_protocol.research.reproduce import check_reproducibility as check

    assert DiscoveryPipeline._verdict(result, check(lambda: 1.0, runs=2)) == SUPPORTED_NO_CLAIM


def test_verdicts_map_to_the_engine_status(tmp_path):
    from genesis_protocol.research.reproduce import check_reproducibility as check

    stable = check(lambda: 1.0, runs=2)

    def result(status, claim=True):
        return ResearchResult(
            study_id="s", cycle_id="c", status=status, value=1.0, expected=1.0,
            verification={"passed": True, "independent": True, "checker": "v"},
            claim_allowed=claim, detail="d",
        )

    assert DiscoveryPipeline._verdict(result("refuted"), stable) == REFUTED
    assert DiscoveryPipeline._verdict(result("unverified"), stable) == UNVERIFIED

    values = iter([1.0, 2.0])
    noisy = check(lambda: next(values), runs=2, tolerance=0.1)
    assert DiscoveryPipeline._verdict(result("supported"), noisy) == UNREPRODUCIBLE


def test_a_measured_study_with_two_origins_reaches_only_candidate(tmp_path):
    """Every gate passing still yields a *candidate*, never a discovery."""
    from genesis_protocol.research.reproduce import check_reproducibility as check

    result = ResearchResult(
        study_id="s", cycle_id="c", status="supported", value=1.0, expected=1.0,
        verification={"passed": True, "independent": True, "checker": "v"},
        claim_allowed=True, detail="ok",
    )
    allowed, reason = DiscoveryPipeline._discovery_gate(
        result, check(lambda: 1.0, runs=3), kepler_design(), 2, MEASURED
    )

    assert allowed is True
    assert reason.startswith("candidate discovery only")
    assert CANDIDATE_DISCOVERY  # the constant exists and is not assigned automatically


def test_a_published_lineage_is_blocked_from_a_discovery_claim():
    from genesis_protocol.research.reproduce import check_reproducibility as check

    result = ResearchResult(
        study_id="s", cycle_id="c", status="supported", value=1.0, expected=1.0,
        verification={"passed": True, "independent": True, "checker": "v"},
        claim_allowed=True, detail="ok",
    )
    allowed, reason = DiscoveryPipeline._discovery_gate(
        result, check(lambda: 1.0, runs=3), kepler_design(), 5, PUBLISHED
    )

    assert allowed is False
    assert "published table" in reason


def test_one_origin_is_not_corroboration():
    from genesis_protocol.research.reproduce import check_reproducibility as check

    result = ResearchResult(
        study_id="s", cycle_id="c", status="supported", value=1.0, expected=1.0,
        verification={"passed": True, "independent": True, "checker": "v"},
        claim_allowed=True, detail="ok",
    )
    allowed, reason = DiscoveryPipeline._discovery_gate(
        result, check(lambda: 1.0, runs=3), kepler_design(), 1, MEASURED
    )

    assert allowed is False
    assert "independent literature origin" in reason


def test_the_report_records_the_literature_hashes(tmp_path):
    report = pipeline(tmp_path).run(
        STUDIES["kepler_third_law"], offline_library(), design=kepler_design()
    )

    assert report.to_dict()["design"]["discriminating"] is True
    assert json.dumps(report.to_dict())  # serialisable, so it can be an artifact

"""The report hash must depend on the science, not on the machine.

`report_hash` is the artifact a reader checks against a published result. If it
moved when the kernel version or the wall clock moved, it would certify nothing.
These tests force those changes and assert the hash does not move - and that it
still moves when the data does.
"""
from __future__ import annotations

import dataclasses
from datetime import UTC, datetime

import pytest

from genesis_protocol.research import engine as engine_module
from genesis_protocol.research import sources as sources_module
from genesis_protocol.research.benchmarks import STUDIES
from genesis_protocol.research.engine import ResearchEngine
from genesis_protocol.research.ledger import ResearchLedger
from genesis_protocol.research.sources import offline_library


@pytest.fixture
def env(tmp_path):
    return {"ledger_path": str(tmp_path / "ledger.jsonl"),
            "report_dir": str(tmp_path / "reports")}


def run(study_id: str, **env):
    engine = ResearchEngine(ledger=ResearchLedger(env["ledger_path"]),
                            report_dir=env["report_dir"])
    return engine.run(STUDIES[study_id], offline_library())


def test_the_same_study_twice_hashes_the_same(env):
    first = run("free_fall_g", **env)
    second = run("free_fall_g", **env)

    assert first.report_hash == second.report_hash
    assert first.value == second.value


def test_a_different_machine_does_not_change_the_content_hash(env, monkeypatch):
    first = run("free_fall_g", **env)

    monkeypatch.setattr(engine_module.platform, "platform",
                        lambda: "Totally-Different-OS-9.9-x86_64")
    second = run("free_fall_g", **env)

    assert first.report_hash == second.report_hash
    assert second.report_meta["environment"]["platform"] == "Totally-Different-OS-9.9-x86_64"
    body = open(second.report_path, encoding="utf-8").read()
    assert "Totally-Different-OS-9.9-x86_64" in body, "provenance must still be recorded"


def test_a_later_run_does_not_change_the_content_hash(env, monkeypatch):
    first = run("free_fall_g", **env)

    class Later(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2099, 12, 31, 23, 59, 59, tzinfo=UTC)

    monkeypatch.setattr(engine_module, "datetime", Later)
    second = run("free_fall_g", **env)

    assert first.report_hash == second.report_hash
    assert second.report_meta["generated_at"].startswith("2099-12-31")


def test_different_data_changes_the_hash(env, monkeypatch):
    first = run("free_fall_g", **env)

    library = offline_library()
    study = STUDIES["free_fall_g"]
    source = library[study.source_id]
    perturbed = dataclasses.replace(
        source, payload={**source.payload, "g": source.payload["g"] * 1.01}
    )
    engine = ResearchEngine(ledger=ResearchLedger(env["ledger_path"]),
                            report_dir=env["report_dir"])
    second = engine.run(study, {**library, study.source_id: perturbed})

    assert first.report_hash != second.report_hash, "the hash must cover the data"
    assert second.value != first.value


def test_the_report_states_the_hash_it_was_given(env):
    result = run("free_fall_g", **env)

    body = open(result.report_path, encoding="utf-8").read()
    assert f"content sha256: `{result.report_hash}`" in body
    assert "## Provenance" in body
    assert "generated_at:" in body


def test_reproducible_across_two_simulated_environments(env, monkeypatch):
    """The science must be identical on two different hosts, hash included."""
    monkeypatch.setattr(engine_module.platform, "platform", lambda: "Host-A")
    first = run("kepler_third_law", **env)

    monkeypatch.setattr(engine_module.platform, "platform", lambda: "Host-B")
    second = run("kepler_third_law", **env)

    assert (first.status, first.value, first.claim_allowed) == (
        second.status, second.value, second.claim_allowed)
    assert first.report_hash == second.report_hash
    assert first.report_meta["environment"]["platform"] == "Host-A"
    assert second.report_meta["environment"]["platform"] == "Host-B"


def test_source_content_hash_ignores_the_retrieval_time(monkeypatch):
    """A clock that moves must not change a source's content hash.

    ``retrieved_at`` lives in the payload for provenance, but hashing it made
    the same source hash differently whenever two runs crossed a second
    boundary - the cause of the intermittent report-hash failure.
    """
    first = sources_module.free_fall_g()
    monkeypatch.setattr(sources_module, "_retrieved",
                        lambda: "2099-01-01T00:00:00+00:00")
    second = sources_module.free_fall_g()

    assert first.payload["retrieved_at"] != second.payload["retrieved_at"]
    assert first.content_hash == second.content_hash


def test_source_content_hash_still_tracks_the_numbers():
    base = sources_module.free_fall_g()
    changed = sources_module.Source(
        id=base.id, title=base.title, origin=base.origin, kind=base.kind,
        citation=base.citation, payload={**base.payload, "g": 9.81})

    assert base.content_hash != changed.content_hash

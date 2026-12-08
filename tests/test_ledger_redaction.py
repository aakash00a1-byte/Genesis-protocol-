"""The ledger stores free text, so what it serves must be redacted.

A payload carries a question, an answer or an error message - arbitrary text a
user or a model produced. Re-serving it verbatim from the history API would
republish any secret pasted into it. ``ResearchLedger.export`` is the read path
for callers: the stored record is untouched (so the hash chain still verifies),
only the copy handed out is redacted.
"""
from __future__ import annotations

import pathlib

from genesis_protocol.research.ledger import ResearchLedger
from genesis_protocol.sangh.history import SanghHistory

SECRET = "sk-" + "a" * 32


def test_export_redacts_a_secret_pasted_into_free_text(tmp_path):
    ledger = ResearchLedger(str(tmp_path / "ledger.jsonl"))
    ledger.append("cycle-1", "question", {"question": f"use {SECRET} please"})

    exported = ledger.export()[0]

    assert SECRET not in exported["payload"]["question"]
    assert "<redacted>" in exported["payload"]["question"]
    assert "please" in exported["payload"]["question"]


def test_export_leaves_the_stored_record_and_the_chain_alone(tmp_path):
    ledger = ResearchLedger(str(tmp_path / "ledger.jsonl"))
    stored = ledger.append("cycle-1", "answer", {"answer": f"token = {SECRET}"})

    ledger.export()

    raw = ledger.entries()[0]
    assert SECRET in raw["payload"]["answer"]
    assert raw["hash"] == stored["hash"]
    assert ledger.verify()["ok"] is True


def test_export_redacts_nested_payload_values(tmp_path):
    ledger = ResearchLedger(str(tmp_path / "ledger.jsonl"))
    ledger.append("cycle-1", "analysis", {
        "members": [{"note": f"key {SECRET}"}],
        "errors": [f"rejected {SECRET}"],
        "count": 3,
    })

    payload = ledger.export()[0]["payload"]

    assert SECRET not in str(payload)
    assert payload["count"] == 3
    assert payload["errors"][0].startswith("rejected ")


def test_export_keeps_ordinary_text_and_chain_fields(tmp_path):
    ledger = ResearchLedger(str(tmp_path / "ledger.jsonl"))
    ledger.append("cycle-1", "verification", {"summary": "CO2 rose 2.1 ppm"})

    exported = ledger.export()[0]
    stored = ledger.entries()[0]

    assert exported["payload"]["summary"] == "CO2 rose 2.1 ppm"
    for field in ("seq", "at", "cycle", "kind", "prev", "hash"):
        assert exported[field] == stored[field]


def test_export_filters_by_cycle_and_applies_the_limit(tmp_path):
    ledger = ResearchLedger(str(tmp_path / "ledger.jsonl"))
    for index in range(3):
        ledger.append("cycle-a", "stage", {"n": index})
    ledger.append("cycle-b", "stage", {"n": 99})

    assert [e["payload"]["n"] for e in ledger.export("cycle-a")] == [0, 1, 2]
    assert [e["payload"]["n"] for e in ledger.export("cycle-a", limit=2)] == [1, 2]
    assert ledger.export("cycle-a", limit=0) == []


def test_sangh_history_export_redacts_what_it_serves(tmp_path):
    history = SanghHistory(str(tmp_path / "sangh.jsonl"))
    history.record("task-1", "analysis", {"answer": f"here it is: {SECRET}"})

    exported = history.export("task-1")

    assert SECRET not in str(exported)
    assert SECRET in str(history.task("task-1"))
    assert history.verify()["ok"] is True


def test_the_history_route_serves_the_redacted_export():
    app_source = (pathlib.Path(__file__).resolve().parents[1] / "web" / "app.py").read_text()
    assert "sangh.history.export(" in app_source
    assert "sangh.history.ledger.entries()" not in app_source


def test_export_redacts_cycle_and_kind_free_text(tmp_path):
    ledger = ResearchLedger(str(tmp_path / "ledger.jsonl"))
    ledger.append(f"cycle-{SECRET}", f"kind-{SECRET}", {"n": 1})

    exported = ledger.export()[0]
    stored = ledger.entries()[0]

    assert SECRET not in exported["cycle"]
    assert SECRET not in exported["kind"]
    assert "<redacted>" in exported["cycle"]
    assert SECRET in stored["cycle"]
    assert ledger.verify()["ok"] is True


def test_the_admin_research_route_serves_the_redacted_export():
    app_source = (pathlib.Path(__file__).resolve().parents[1] / "web" / "app.py").read_text()
    assert "entries = ledger.export()" in app_source
    assert "entries = ledger.entries()" not in app_source

"""Genesis's own bits: a capability is 1 only when it is true right now.

The point of these tests is the honesty of the reading, not the formatting. A
bit that reports 1 because it was hardcoded is worse than no bit at all: it is
the same failure as a health check that only proves the process is alive.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from genesis_protocol.agentic.bits import compute_bits, render_bits, summary


class _Provider:
    def __init__(self, model="gpt-4.1-mini", configured=True):
        self._model = model
        self._configured = configured
        self.ENV_VAR = "SOME_KEY"

    def is_configured(self):
        return self._configured

    def get_default_model(self):
        return self._model


class _Chain:
    def __init__(self, providers):
        self._providers = providers


def _bits(**kwargs):
    return {bit.name: bit for bit in compute_bits(**kwargs)}


def test_the_service_bit_is_on_when_the_code_runs():
    assert _bits()["service"].value == 1


def test_no_owner_ids_means_the_gate_is_off(monkeypatch):
    monkeypatch.delenv("GLUTEN_OWNER_IDS", raising=False)

    bits = _bits()

    assert bits["owner_gate"].value == 0
    assert "fail closed" in bits["owner_gate"].fix


def test_one_owner_leaves_the_second_approver_off(monkeypatch):
    monkeypatch.setenv("GLUTEN_OWNER_IDS", "111222333")

    bits = _bits()

    assert bits["owner_gate"].value == 1
    assert bits["second_approver"].value == 0
    assert "/approve" in bits["second_approver"].fix


def test_two_owners_turn_the_second_approver_on(monkeypatch):
    monkeypatch.setenv("GLUTEN_OWNER_IDS", "111222333,444555666")

    assert _bits()["second_approver"].value == 1


def test_providers_bit_counts_what_is_usable():
    chain = _Chain({
        "openai": _Provider(configured=True),
        "claude": _Provider(configured=False),
    })

    bits = _bits(chain=chain)

    assert bits["providers"].value == 1
    assert "1/2 usable" in bits["providers"].detail
    assert "claude" in bits["providers"].detail


def test_no_usable_provider_is_a_zero():
    chain = _Chain({"claude": _Provider(configured=False)})

    assert _bits(chain=chain)["providers"].value == 0


def test_a_model_without_catalog_data_is_named():
    chain = _Chain({"openai": _Provider(model="gpt-4.1-mini"),
                    "mystery": _Provider(model="made-up-model-9")})

    bits = _bits(chain=chain)

    assert bits["model_catalog"].value == 0
    assert "mystery" in bits["model_catalog"].detail


def test_catalog_bit_is_on_when_every_model_has_data():
    chain = _Chain({"openai": _Provider(model="gpt-4.1-mini"),
                    "gemini": _Provider(model="gemini-2.5-flash")})

    assert _bits(chain=chain)["model_catalog"].value == 1


def test_version_bit_reads_the_package():
    assert _bits()["version"].value == 1


def test_summary_names_the_bits_that_are_off(monkeypatch):
    monkeypatch.setenv("GLUTEN_OWNER_IDS", "111222333")
    chain = _Chain({"openai": _Provider()})

    counts = summary(compute_bits(chain=chain))

    assert counts["total"] == 7
    assert "second_approver" in counts["off"]
    assert counts["on"] + len(counts["off"]) == counts["total"]


def test_render_prints_a_fix_only_for_the_bits_that_are_off(monkeypatch):
    monkeypatch.setenv("GLUTEN_OWNER_IDS", "111222333")

    text = render_bits(compute_bits(chain=_Chain({"openai": _Provider()})))

    assert "[0] second_approver" in text
    assert "fix: add a second Telegram id" in text
    assert "[1] service" in text


def test_the_bits_command_and_the_api_agree(monkeypatch, tmp_path):
    import web.app as appmod
    from genesis_protocol.updates import handle_command

    monkeypatch.setattr(appmod, "TELEGRAM_TASK_QUEUE", str(tmp_path / "tasks.json"))
    monkeypatch.setattr(appmod, "TELEGRAM_REPLY_QUEUE", str(tmp_path / "replies.json"))

    text = handle_command("/bits", None)
    assert text and text.startswith("Genesis bits:")

    response = appmod.app.test_client().get("/api/bits")
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["summary"]["total"] == len(payload["bits"])
    assert {bit["name"] for bit in payload["bits"]} == {
        "service", "owner_gate", "second_approver", "providers", "model_catalog",
        "version", "continuity",
    }


def test_the_api_never_reports_an_owner_id(monkeypatch, tmp_path):
    import web.app as appmod

    monkeypatch.setattr(appmod, "TELEGRAM_TASK_QUEUE", str(tmp_path / "tasks.json"))
    monkeypatch.setattr(appmod, "TELEGRAM_REPLY_QUEUE", str(tmp_path / "replies.json"))
    monkeypatch.setenv("GLUTEN_OWNER_IDS", "987654321")

    body = appmod.app.test_client().get("/api/bits").get_data(as_text=True)

    assert "987654321" not in body
    assert "1 Telegram owner id(s)" in body


def test_continuity_needs_both_the_page_and_a_second_approver(monkeypatch):
    monkeypatch.setenv("GLUTEN_OWNER_IDS", "111222333")
    assert _bits()["continuity"].value == 0

    monkeypatch.setenv("GLUTEN_OWNER_IDS", "111222333,444555666")
    assert _bits()["continuity"].value == 1


def test_continuity_is_off_when_the_page_is_missing(monkeypatch, tmp_path):
    from genesis_protocol.agentic import bits as bits_module

    monkeypatch.setenv("GLUTEN_OWNER_IDS", "111222333,444555666")
    monkeypatch.setattr(bits_module, "_runbook_path", lambda: tmp_path / "missing.md")

    bit = _bits()["continuity"]

    assert bit.value == 0
    assert "no takeover page" in bit.detail


def test_second_approver_says_it_counts_ids_not_people(monkeypatch):
    monkeypatch.setenv("GLUTEN_OWNER_IDS", "111222333,444555666")

    assert "ids, not people" in _bits()["second_approver"].detail


def test_placeholder_ids_do_not_read_as_owners(monkeypatch):
    """Live: GLUTEN_OWNER_IDS was "1,51" and the gate reported two approvers."""
    monkeypatch.setenv("GLUTEN_OWNER_IDS", "1,51")

    bits = _bits()

    assert bits["owner_gate"].value == 0
    assert bits["second_approver"].value == 0
    assert "cannot be Telegram user ids" in bits["owner_gate"].detail
    assert "userinfobot" in bits["owner_gate"].fix


def test_one_real_id_beside_a_placeholder_counts_once(monkeypatch):
    monkeypatch.setenv("GLUTEN_OWNER_IDS", "1,111222333")

    bits = _bits()

    assert bits["owner_gate"].value == 1
    assert bits["second_approver"].value == 0
    assert "1 Telegram owner id(s)" in bits["owner_gate"].detail

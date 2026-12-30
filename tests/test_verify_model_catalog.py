"""The drift check itself: does it notice a wrong number, and stay quiet otherwise?

``scripts/verify_model_catalog.py`` talks to the network, so its comparison
logic is exercised here against fixtures instead. A checker that never fires is
worse than no checker: the catalog would look verified forever.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _load():
    spec = importlib.util.spec_from_file_location(
        "verify_model_catalog", ROOT / "scripts" / "verify_model_catalog.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_normalize_folds_the_spellings_together():
    module = _load()
    for spelling in (
        "claude-sonnet-4.5",
        "anthropic/claude-sonnet-4.5",
        "claude-sonnet-4-5-20250929",
        "anthropic/claude-sonnet-4-5",
    ):
        assert module.normalize(spelling) == "claude-sonnet-4-5"


def test_a_matching_catalog_reports_nothing():
    module = _load()
    catalog = {"gemini-2.5-flash": {"provider": "gemini", "context_window": 1048576,
                                    "max_tokens": 65536}}
    live = {"gemini-2.5-flash": {"context_window": 1048576, "max_tokens": 65536,
                                 "source": "google"}}

    assert module.compare(catalog, live) == []


def test_a_wrong_context_window_is_reported():
    module = _load()
    catalog = {"gpt-4.1-mini": {"provider": "openai", "context_window": 128000}}
    live = {"openai/gpt-4.1-mini": {"context_window": 1047576, "source": "openrouter"}}

    findings = module.compare(catalog, live)

    assert findings == [{"model": "gpt-4.1-mini", "kind": "value",
                         "field": "context_window", "catalog": 128000, "live": 1047576}]


def test_a_model_the_vendor_dropped_is_reported_as_retired():
    module = _load()
    catalog = {"claude-3-5-sonnet-20241022": {"provider": "claude"}}

    findings = module.compare(catalog, {"claude-sonnet-4-5": {"source": "anthropic"}})

    assert [(f["model"], f["kind"]) for f in findings] == [
        ("claude-3-5-sonnet-20241022", "retired")
    ]


def test_an_aggregator_dropping_a_model_is_not_a_retirement():
    """Absence from OpenRouter proves nothing about the vendor."""
    module = _load()
    catalog = {"claude-3-5-sonnet-20241022": {"provider": "claude", "context_window": 200000}}

    findings = module.compare(catalog, {"claude-sonnet-4.5": {"source": "openrouter"}})

    assert findings[0]["kind"] == "unlisted"
    assert findings[0]["sources"] == ["openrouter"]


def test_openrouter_is_not_allowed_to_correct_max_tokens():
    """Its max_completion_tokens changed between two calls in one afternoon."""
    module = _load()
    catalog = {"gpt-4o": {"provider": "openai", "max_tokens": 16384}}
    live = {"openai/gpt-4o": {"max_tokens": 4096, "source": "openrouter"}}

    assert module.compare(catalog, live) == []


def test_google_may_correct_max_tokens():
    module = _load()
    catalog = {"gemini-2.5-flash": {"provider": "gemini", "max_tokens": 8192}}
    live = {"gemini-2.5-flash": {"max_tokens": 65536, "source": "google"}}

    findings = module.compare(catalog, live)

    assert [f["field"] for f in findings] == ["max_tokens"]


def test_only_the_named_families_are_checked():
    module = _load()
    catalog = {"deepseek-chat": {"provider": "deepseek", "context_window": 1}}
    live = {"deepseek-chat": {"context_window": 2, "source": "openrouter"}}

    assert module.compare(catalog, live) == []

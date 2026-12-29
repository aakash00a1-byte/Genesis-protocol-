"""The routing catalog must carry real numbers for Claude, Gemini and GPT.

The catalog is a copy of vendor facts, and it had drifted in ways that matter:

  * ``gpt-4.1-mini`` was the chain's default model and had no entry at all, so
    the scoring engine could not rank the model it actually calls first.
  * Gemini entries understated the context window and the output limit
    (8,192 against Google's 65,536), which truncates long answers.
  * Claude's provider pointed at ``claude-3-5-sonnet-20241022``, retired by
    Anthropic - a 404 that reads exactly like a bad credential.

Every number asserted here was read from Google's ``v1beta/models`` endpoint or
OpenRouter's public model list on 2026-12-29. ``scripts/verify_model_catalog.py``
re-runs that comparison; these tests hold the values themselves.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from genesis_protocol.ai.scoring_engine import CATALOG_VERIFIED_ON, ScoringEngine, catalog_lookup

CATALOG = ScoringEngine.MODEL_CATALOG


@pytest.mark.parametrize("model,provider,context,max_tokens", [
    ("gpt-4.1-mini", "openai", 1047576, 32768),
    ("gpt-4.1", "openai", 1047576, 32768),
    ("gpt-5", "openai", 400000, 128000),
    ("claude-sonnet-4-5", "claude", 1000000, 64000),
    ("claude-opus-4-1", "claude", 200000, 32000),
    ("claude-haiku-4-5", "claude", 200000, 64000),
    ("gemini-3.5-flash", "gemini", 1048576, 65536),
    ("gemini-3.1-pro-preview", "gemini", 1048576, 65536),
])
def test_current_models_carry_vendor_numbers(model, provider, context, max_tokens):
    entry = CATALOG[model]
    assert entry["provider"] == provider
    assert entry["context_window"] == context
    assert entry["max_tokens"] == max_tokens


@pytest.mark.parametrize("model,context,max_tokens", [
    ("gemini-flash-latest", 1048576, 65536),
    ("gemini-2.5-flash", 1048576, 65536),
    ("gemini-2.5-pro", 1048576, 65536),
])
def test_gemini_limits_match_googles_own_endpoint(model, context, max_tokens):
    """These three understated the output limit by 8x before."""
    entry = CATALOG[model]
    assert entry["context_window"] == context
    assert entry["max_tokens"] == max_tokens


@pytest.mark.parametrize("model,expected_input,expected_output", [
    ("gpt-4.1-mini", 0.40, 1.60),
    ("gpt-5", 1.25, 10.00),
    ("claude-sonnet-4-5", 3.00, 15.00),
    ("claude-opus-4-1", 15.00, 75.00),
    ("gemini-3.5-flash", 1.50, 9.00),
])
def test_prices_are_recorded_per_million_tokens(model, expected_input, expected_output):
    pricing = CATALOG[model]["pricing_usd_per_mtok"]
    assert pricing == {"input": expected_input, "output": expected_output}


def test_every_new_entry_says_when_it_was_checked():
    assert CATALOG_VERIFIED_ON == "2026-12-29"


@pytest.mark.parametrize("spelling,expected", [
    ("gpt-4.1-mini", "gpt-4.1-mini"),
    ("openai/gpt-4.1-mini", "gpt-4.1-mini"),
    ("gemini-2.5-flash", "gemini-2.5-flash"),
    ("claude-sonnet-4.5", "claude-sonnet-4-5"),
    ("claude-sonnet-4-5-20250929", "claude-sonnet-4-5"),
    ("anthropic/claude-opus-4.1", "claude-opus-4-1"),
    ("gpt-4o-2024-11-20", "gpt-4o"),
])
def test_lookup_understands_every_spelling_a_vendor_uses(spelling, expected):
    """A bare dict lookup called all of these "no data"."""
    assert catalog_lookup(spelling) is CATALOG[expected]


def test_lookup_returns_nothing_for_an_unknown_model():
    assert catalog_lookup("meta-llama/Llama-3.3-70B-Instruct") is None
    assert catalog_lookup(None) is None
    assert catalog_lookup("") is None


def test_the_claude_provider_no_longer_defaults_to_a_retired_model():
    from genesis_protocol.ai.providers.claude_provider import ClaudeProvider

    provider = ClaudeProvider()
    default = provider.get_default_model()

    assert default == "claude-sonnet-4-5"
    assert catalog_lookup(default) is not None, "the default model has no catalog entry"
    for model in provider.get_models():
        assert catalog_lookup(model) is not None, f"{model} is not in the catalog"


def test_a_skipped_provider_still_shows_what_it_would_use():
    """Claude had no key, so the roster said nothing at all about it."""

    class _Provider:
        ENV_VAR = "ANTHROPIC_API_KEY"

        def is_configured(self):
            return False

        def get_default_model(self):
            return "claude-sonnet-4-5"

    from genesis_protocol.agentic.identity import describe_runtime

    class _Chain:
        _providers = {"claude": _Provider()}

    entry = describe_runtime(_Chain())["providers"][0]

    assert entry["available"] is False
    assert entry["would_use"] == "claude-sonnet-4-5"
    assert entry["catalog"]["context_window"] == 1000000
    assert entry["catalog"]["pricing_usd_per_mtok"] == {"input": 3.0, "output": 15.0}

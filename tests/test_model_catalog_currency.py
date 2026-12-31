"""The routing catalog must name real models, and must not repeat keys.

Model names rot: a pinned name that the vendor retires returns 404/410, which
reads like a broken key (see AGENTS.md). The entries added here were verified
against the vendor's own API on 2026-12-19 - the model listed *and* answered a
real call. These tests hold that data and the two defects it exposed.

Later addition (2026-12-28): ``qwen/qwen4-35b-a3b`` on NVIDIA NIM. Listed by
``integrate.api.nvidia.com/v1/models`` with ``context_window`` 1048576, and a
real call answered ``17*23 -> 391``. Cerebras was rejected in the same pass
because every call returned ``402 payment_required`` - a key that exists is not
a free tier.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from genesis_protocol.ai.scoring_engine import ScoringEngine, catalog_lookup


def test_the_verified_new_models_are_routable():
    catalog = ScoringEngine.MODEL_CATALOG
    assert catalog["gemini-4-helium"]["provider"] == "gemini"
    assert catalog["ministral-14b-latest"]["provider"] == "mistral"
    assert catalog["codestral-latest"]["provider"] == "mistral"


@pytest.mark.parametrize("model,context", [
    ("gemini-4-helium", 1048576),
    ("ministral-14b-latest", 262144),
    ("codestral-latest", 256000),
])
def test_context_windows_match_the_vendor(model, context):
    assert ScoringEngine.MODEL_CATALOG[model]["context_window"] == context


def test_every_catalog_provider_is_a_real_provider():
    from genesis_protocol.ai.provider_chain import ProviderChain

    chain = ProviderChain()
    known = set(chain._providers)
    unknown = {m: i["provider"] for m, i in ScoringEngine.MODEL_CATALOG.items()
               if i["provider"] not in known}
    assert unknown == {}, f"catalog names providers that do not exist: {unknown}"


def test_the_catalog_has_no_duplicate_keys():
    """A dict literal with a repeated key silently keeps only the last one.

    The ``fast`` intent weights once repeated ``deepseek-chat``/``mistral-small``
    seven times, which is invisible at runtime and easy to keep growing.
    """
    source = (ROOT / "genesis_protocol" / "ai" / "scoring_engine.py").read_text()
    tree = ast.parse(source)
    offenders = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Dict):
            continue
        seen = {}
        for key in node.keys:
            if isinstance(key, ast.Constant) and isinstance(key.value, str):
                seen[key.value] = seen.get(key.value, 0) + 1
        dupes = {k: n for k, n in seen.items() if n > 1}
        if dupes:
            offenders.append((node.lineno, dupes))
    assert offenders == [], f"duplicate dict keys: {offenders}"


def test_new_models_score_for_the_intents_they_were_added_for():
    weights = ScoringEngine.INTENT_WEIGHTS
    assert "gemini-4-helium" in weights["fast"]
    assert "gemini-4-helium" in weights["coding"]
    assert "codestral-latest" in weights["coding"]
    assert "ministral-14b-latest" in weights["reasoning"]


# --- 2026-12-29 re-verification against the vendors' own endpoints -----------
#
# Every model below was probed on that date with the configured key: the
# vendor's ``/models`` list first, then one real chat/completion call. Only the
# failures the vendor itself states are acted on. A 429 (quota) or a 503 (high
# demand) says nothing about the model - ``gemini-4-helium`` answered with
# content on the second try after a 503 - so those entries stay.

RETIRED_MODEL_IDS = [
    # Google: 404 "no longer available to new users ... use models/gemini-3.8-flash"
    "gemini-2.5-pro",
    # api.mistral.ai/v1/models does not list it; a call answers 403 tier_not_allowed
    "mistral-large-4",
    # NVIDIA: 410 Gone, and absent from /v1/models
    "meta/llama-3.2-90b-vision-instruct",
]


@pytest.mark.parametrize("model", RETIRED_MODEL_IDS)
def test_a_model_the_vendor_no_longer_serves_is_not_routable(model):
    assert model not in ScoringEngine.MODEL_CATALOG


def test_the_retired_gemini_pro_is_replaced_by_the_model_google_names():
    """Google's 404 names the successor, so routing follows the vendor."""
    entry = ScoringEngine.MODEL_CATALOG["gemini-3.8-flash"]
    assert entry["provider"] == "gemini"
    assert entry["context_window"] == 1048576
    assert entry["max_tokens"] == 65536


def test_the_retired_nvidia_vision_model_is_replaced_by_a_live_one():
    entry = ScoringEngine.MODEL_CATALOG["nvidia/nemotron-3.5-super-vl-120b-a12b"]
    assert entry["provider"] == "nvidia"
    assert "vision" in entry["capabilities"]
    # NVIDIA's /models publishes no limits, so this is OpenRouter's figure.
    assert entry["context_window"] == 1048576
    assert entry["data_source"] == "openrouter"


def test_nvidia_models_are_keyed_by_the_id_nvidia_serves():
    """The bare name answered 404; the prefixed id answered with content."""
    catalog = ScoringEngine.MODEL_CATALOG
    assert "nvidia/nemotron-3.5-lightning-30b-a3b" in catalog
    assert "nemotron-3.5-lightning-30b-a3b" not in catalog
    assert catalog["nvidia/nemotron-3.5-lightning-30b-a3b"]["context_window"] == 262144


def test_the_nvidia_provider_default_now_has_catalog_data():
    """``agentic.bits`` flags a usable provider whose model has no entry."""
    from genesis_protocol.ai.providers.openai_compatible import NvidiaProvider

    assert catalog_lookup(NvidiaProvider.DEFAULT_MODEL) is not None


@pytest.mark.parametrize("model,context", [
    # api.mistral.ai/v1/models max_context_length (the entry said 128000)
    ("ministral-8b-latest", 262144),
    # api.orcarouter.ai/v1/models context_length (the entry said 1024000)
    ("qwen/qwen3.8-27b", 262144),
])
def test_context_windows_come_from_the_serving_api(model, context):
    assert ScoringEngine.MODEL_CATALOG[model]["context_window"] == context


def test_the_orcarouter_price_comes_from_orcarouter():
    """The router bills 0.33/2.40 per Mtok, not the aggregator's 0.06/1.96."""
    pricing = ScoringEngine.MODEL_CATALOG["qwen/qwen3.8-27b"]["pricing_usd_per_mtok"]
    assert pricing == {"input": 0.33, "output": 2.40}


def test_the_deepseek_flash_price_matches_the_route_that_serves_it():
    """It recorded 0.01/0.06 per Mtok, a figure no source published.

    ``deepseek-flash`` is reached through OpenRouter, so the entry names that
    route as its source; ``~deepseek/deepseek-flash-latest`` publishes 1048576
    context and 0.30/1.20 per Mtok (re-read 2026-12-30). A price 30x under the
    real one makes a paid model look free, and cost_tier alone cannot catch it.
    """
    entry = ScoringEngine.MODEL_CATALOG["deepseek-flash"]
    assert entry["data_source"] == "openrouter"
    assert entry["context_window"] == 1048576
    assert entry["pricing_usd_per_mtok"] == {"input": 0.30, "output": 1.20}


def test_every_intent_weight_names_a_catalog_model():
    """``fast`` carried ``mistral-small``, a model the catalog has never had."""
    catalog = set(ScoringEngine.MODEL_CATALOG)
    orphans = {intent: sorted(set(weights) - catalog)
               for intent, weights in ScoringEngine.INTENT_WEIGHTS.items()
               if set(weights) - catalog}
    assert orphans == {}


def test_the_replacement_model_scores_for_the_intents_the_retired_one_did():
    weights = ScoringEngine.INTENT_WEIGHTS
    for intent in ("reasoning", "long_context", "vision", "analysis"):
        assert "gemini-3.8-flash" in weights[intent], intent
        assert "gemini-2.5-pro" not in weights[intent], intent


def test_the_verified_nvidia_model_is_routable():
    entry = ScoringEngine.MODEL_CATALOG["qwen/qwen4-35b-a3b"]
    assert entry["provider"] == "nvidia"
    assert entry["context_window"] == 1048576
    # It scored, but below the models production already picks for reasoning.
    # ``gemini-2.5-pro`` was retired in this same branch, so the comparison is
    # against its successor rather than an id the vendor no longer serves.
    reasoning = ScoringEngine.INTENT_WEIGHTS["reasoning"]
    assert reasoning["qwen/qwen4-35b-a3b"] == 0.72
    assert reasoning["qwen/qwen4-35b-a3b"] < min(
        reasoning["gemini-3.8-flash"], reasoning["gpt-4o"]
    )


# --- 2026-12-31: the Groq entries, against Groq's own model table ------------
#
# Two defects, both found on that pass:
#   * ``openai/gpt-oss-120b`` carried ``32768``/``4096``, which are the numbers
#     in the *name* of the model it sat next to (``mixtral-8x7b-32768``), not
#     Groq's. Groq publishes 131,072 context / 65,536 max completion for it, and
#     OpenRouter lists the same id at 131,072.
#   * ``mixtral-8x7b-32768`` was shut down on 03/20/25 (Groq's deprecations
#     page). Groq's own recommended replacement, ``mistral-saba-24b``, is gone
#     too, so the entry points at ``openai/gpt-oss-20b`` - the cheapest model
#     Groq still lists for a developer key.
#
# Groq's ``/v1/models`` does not publish either limit and the key available to
# this checkout is refused there (401 invalid_api_key), so the figures come from
# console.groq.com/docs/models (CONTEXT WINDOW / MAX COMPLETION TOKENS).


def test_groq_gpt_oss_120b_limits_come_from_groq():
    entry = ScoringEngine.MODEL_CATALOG["openai/gpt-oss-120b"]
    assert entry["context_window"] == 131072
    assert entry["max_tokens"] == 65536
    assert entry["pricing_usd_per_mtok"] == {"input": 0.33, "output": 0.71}


@pytest.mark.parametrize("model", [
    # shut down 03/20/25, and absent from Groq's current model table
    "mixtral-8x7b-32768",
    # the replacement Groq recommended for it, itself no longer served
    "mistral-saba-24b",
])
def test_a_groq_model_that_was_shut_down_is_not_routable(model):
    assert model not in ScoringEngine.MODEL_CATALOG


def test_the_groq_replacement_carries_groqs_numbers():
    entry = ScoringEngine.MODEL_CATALOG["openai/gpt-oss-20b"]
    assert entry["provider"] == "groq"
    assert entry["context_window"] == 131072
    assert entry["max_tokens"] == 65536
    assert entry["pricing_usd_per_mtok"] == {"input": 0.17, "output": 0.36}


def test_the_groq_replacement_scores_for_the_intents_the_retired_one_did():
    weights = ScoringEngine.INTENT_WEIGHTS
    for intent, value in (("coding", 0.70), ("creative", 0.50), ("fast", 0.90)):
        assert weights[intent]["openai/gpt-oss-20b"] == value, intent
        assert "mixtral-8x7b-32768" not in weights[intent], intent


# --- 2026-12-31: Thinking Machines Inkling 2 Mini on NVIDIA NIM --------------
#
# Read from the launch coverage of that day (Google News RSS): Thinking Machines
# released Inkling 2 Mini on 2026-12-11 - open weights, apache-2.0, 26.4B MoE.
# The two gates for a catalog entry are "free-tier usable" and "verified with a
# real call", and the launch feed's own newest model (Kimi K3.2 Flash) failed
# the first one here: OpenRouter answers 401 for the key in this checkout,
# NVIDIA does not list it, OrcaRouter does not serve it, and Cerebras answers
# 402 payment_required. Gemini could not be verified at all that day - every
# model on the key, including the catalogued ``gemini-3.8-flash``, returned 429
# quota exceeded. Inkling 2 Mini passed both: listed by
# integrate.api.nvidia.com/v1/models and answering a real call through
# NvidiaProvider (17*23 -> 391, finish_reason stop, 78 tokens, 1.6s).
#
# NVIDIA publishes no limits for it, so the context window is the model's own
# ``model_max_length`` from its HF config and no output limit is recorded.


def test_inkling_2_mini_is_routable_on_the_free_nvidia_tier():
    entry = ScoringEngine.MODEL_CATALOG["thinkingmachines/inkling-2-mini"]
    assert entry["provider"] == "nvidia"
    assert entry["context_window"] == 1048576
    assert entry["cost_tier"] == 1
    assert "max_tokens" not in entry


def test_inkling_2_mini_is_keyed_by_the_id_nvidia_serves():
    """NVIDIA serves the ``thinkingmachines/`` prefix, so the bare name is wrong."""
    catalog = ScoringEngine.MODEL_CATALOG
    assert "inkling-2-mini" not in catalog
    assert catalog_lookup("thinkingmachines/inkling-2-mini") is not None


def test_adding_inkling_2_mini_switches_no_default():
    """The order was to add a model, not to reroute production to it."""
    from genesis_protocol.ai.providers.openai_compatible import NvidiaProvider

    assert NvidiaProvider.DEFAULT_MODEL != "thinkingmachines/inkling-2-mini"
    for intent, weights in ScoringEngine.INTENT_WEIGHTS.items():
        assert "thinkingmachines/inkling-2-mini" not in weights, intent

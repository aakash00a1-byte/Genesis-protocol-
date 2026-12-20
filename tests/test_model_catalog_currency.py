"""The routing catalog must name real models, and must not repeat keys.

Model names rot: a pinned name that the vendor retires returns 404/410, which
reads like a broken key (see AGENTS.md). The entries added here were verified
against the vendor's own API on 2026-12-19 - the model listed *and* answered a
real call. These tests hold that data and the two defects it exposed.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from genesis_protocol.ai.scoring_engine import ScoringEngine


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

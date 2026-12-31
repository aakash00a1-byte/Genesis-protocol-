"""A live-data question must reach its provider with real parameters.

Both defects pinned here were found by driving the tools end to end with the
questions a user actually asks, and both ended in a fabricated number:

- The FX extractor treated any three-letter word as a currency code, so "what is
  the exchange rate of euro to rupee" asked the provider for THE->INR, got HTTP
  404, and the model was left to answer from memory.
- A coin named the way a person names it ("shiba inu") was passed through
  untouched, so CoinGecko had no such id and Coinbase had no such ticker: a real
  coin answered "no price".

No test here reaches the network.
"""

import asyncio
from unittest.mock import patch

import pytest

from genesis_protocol.ai.agent import GenesisAgent
from genesis_protocol.integrations import live_facts


def _agent():
    return GenesisAgent.__new__(GenesisAgent)


@pytest.mark.parametrize("query,base,quote", [
    ("what is the exchange rate of euro to rupee", "EUR", "INR"),
    ("how much is 100 dollars in rupees", "USD", "INR"),
    ("USD to INR exchange rate", "USD", "INR"),
    ("convert 100 usd to inr", "USD", "INR"),
    ("usd to jpy", "USD", "JPY"),
    ("dollar to rupee rate", "USD", "INR"),
])
def test_the_pair_is_extracted_from_the_question(query, base, quote):
    params = _agent()._build_tool_params("get_exchange_rate", query)
    assert (params["base"], params["quote"]) == (base, quote)


@pytest.mark.parametrize("query", [
    "what is the exchange rate of euro to rupee",
    "how much is 100 dollars in rupees",
    "the exchange rate for you and me",
    "rate for the best currency",
])
def test_an_english_word_is_never_taken_as_a_currency_code(query):
    params = _agent()._build_tool_params("get_exchange_rate", query)
    assert params["base"] in live_facts.CURRENCY_CODES
    assert params["quote"] in live_facts.CURRENCY_CODES


def test_the_pair_follows_the_sentence_not_a_dict_order():
    """A reciprocal rate is a wrong answer, not a formatting detail."""
    params = _agent()._build_tool_params(
        "get_exchange_rate", "what is the exchange rate of euro to rupee"
    )
    assert params["base"] == "EUR"


def test_an_unknown_code_is_refused_without_a_request():
    class _Exploding:
        def __init__(self, *a, **k):
            raise AssertionError("no request should be made for a non-currency")

    with patch.object(live_facts.httpx, "AsyncClient", _Exploding):
        result = asyncio.run(live_facts.get_exchange_rate("THE", "INR"))

    assert "not a currency code" in result["error"]


@pytest.mark.parametrize("name,coin_id", [
    ("shiba inu", "shiba-inu"),
    ("shiba", "shiba-inu"),
    ("bitcoin", "bitcoin"),
    ("eth", "ethereum"),
    ("polygon", "matic-network"),
])
def test_a_coin_name_resolves_to_the_provider_id(name, coin_id):
    assert live_facts._resolve_coin(name) == coin_id


def test_a_multi_word_coin_asks_the_provider_for_its_id():
    asked = {}

    class _Resp:
        status_code = 200

        def __init__(self, payload):
            self._p = payload

        def json(self):
            return self._p

    class _Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, **kwargs):
            asked["ids"] = kwargs.get("params", {}).get("ids")
            return _Resp({"shiba-inu": {"inr": 0.00028, "usd": 0.000003}})

    with patch.object(live_facts.httpx, "AsyncClient", return_value=_Client()):
        data = asyncio.run(live_facts.get_crypto_price("shiba inu"))

    assert asked["ids"] == "shiba-inu"
    assert data["price_usd"] == 0.000003


def test_a_multi_word_coin_still_has_a_fallback_ticker():
    """The Coinbase fallback keyed on the id, so it needs the resolved one."""
    assert live_facts._CRYPTO_TICKERS[live_facts._resolve_coin("shiba inu")] == "SHIB"


def test_an_empty_coin_is_still_refused():
    assert "error" in asyncio.run(live_facts.get_crypto_price(""))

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


class _FxResponse:
    def __init__(self, status_code, payload=None):
        self.status_code = status_code
        self._payload = payload or {}

    def json(self):
        return self._payload


class _FxClient:
    """Answers per host so the ECB provider and its fallback differ."""

    def __init__(self, frankfurter, er_api):
        self._frankfurter = frankfurter
        self._er_api = er_api
        self.urls = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def get(self, url, **kwargs):
        self.urls.append(url)
        if "frankfurter" in url:
            return self._frankfurter
        if "er-api" in url:
            return self._er_api
        raise AssertionError(f"unexpected url {url}")


def test_a_currency_against_itself_is_one_not_a_provider_error():
    """Frankfurter answers 422 for USD->USD, which read as a provider outage."""

    class _Exploding:
        def __init__(self, *a, **k):
            raise AssertionError("a same-currency rate needs no request")

    with patch.object(live_facts.httpx, "AsyncClient", _Exploding):
        result = asyncio.run(live_facts.get_exchange_rate("USD", "usd "))

    assert result["rate"] == 1.0
    assert "error" not in result


def test_a_pair_the_ecb_does_not_publish_uses_the_wide_fallback():
    """AED is a valid ISO code outside the ECB basket: 404, not a rate."""
    client = _FxClient(
        _FxResponse(404),
        _FxResponse(200, {
            "result": "success",
            "rates": {"AED": 3.6725},
            "time_last_update_unix": 1798675351,
        }),
    )
    with patch.object(live_facts.httpx, "AsyncClient", return_value=client):
        result = asyncio.run(live_facts.get_exchange_rate("USD", "AED"))

    assert result["rate"] == 3.6725
    assert result["rate_date"] == "2026-12-31"
    assert "open.er-api" in result["source"]
    assert any("frankfurter" in u for u in client.urls)


def test_both_fx_providers_failing_is_an_error_never_a_number():
    client = _FxClient(
        _FxResponse(404),
        _FxResponse(200, {"result": "error", "error-type": "unsupported-code"}),
    )
    with patch.object(live_facts.httpx, "AsyncClient", return_value=client):
        result = asyncio.run(live_facts.get_exchange_rate("USD", "AED"))

    assert "rate" not in result
    assert "frankfurter HTTP 404" in result["error"]
    assert "open.er-api" in result["error"]


def test_the_ecb_rate_still_wins_when_it_can_answer():
    """The fallback must not shadow the reference rate on a covered pair."""
    client = _FxClient(
        _FxResponse(200, {"rates": {"INR": 93.68}, "date": "2026-12-30"}),
        _FxResponse(200, {"result": "success", "rates": {"INR": 93.77}}),
    )
    with patch.object(live_facts.httpx, "AsyncClient", return_value=client):
        result = asyncio.run(live_facts.get_exchange_rate("USD", "INR"))

    assert result["rate"] == 93.68
    assert "frankfurter" in result["source"]
    assert not any("er-api" in u for u in client.urls)

"""Key-free search fallback, and the web_search tool that uses it.

The web_search tool used to import ``TavilyIntegration``, a name that does not
exist, so every call raised ImportError and no search ever ran. The tool now
uses ``TavilyClient`` when configured and falls back to key-free providers.
Network calls are faked here so the tests are deterministic.
"""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


class _FakeResponse:
    def __init__(self, status_code=200, text="", payload=None):
        self.status_code = status_code
        self.text = text
        self._payload = payload or {}

    def json(self):
        return self._payload


class TestKeyFreeParsing:
    def test_duckduckgo_html_is_parsed_and_urls_unwrapped(self):
        from genesis_protocol.integrations.key_free_search import KeyFreeSearch

        html = (
            '<a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fx">'
            'Example Title</a>'
            '<a class="result__snippet" href="#">Snippet text</a>'
            '</div></div></div>'
        )
        search = KeyFreeSearch()
        search._client.post = AsyncMock(return_value=_FakeResponse(text=html))

        results = _run(search._search_duckduckgo("q", 5))

        assert results[0]["title"] == "Example Title"
        assert results[0]["url"] == "https://example.com/x"
        assert results[0]["content"] == "Snippet text"

    def test_google_news_rss_is_parsed(self):
        from genesis_protocol.integrations.key_free_search import KeyFreeSearch

        rss = (
            "<item><title>Headline One</title><link>https://n.example/1</link>"
            "<pubDate>Fri, 13 Nov 2026 00:00:00 GMT</pubDate></item>"
        )
        search = KeyFreeSearch()
        search._client.get = AsyncMock(return_value=_FakeResponse(text=rss))

        results = _run(search._search_google_news("q", 5))

        assert results[0]["title"] == "Headline One"
        assert results[0]["url"] == "https://n.example/1"

    def test_search_returns_first_provider_with_results(self):
        from genesis_protocol.integrations import key_free_search as kfs

        search = kfs.KeyFreeSearch()
        search._search_duckduckgo = AsyncMock(return_value=[{"title": "t", "url": "u", "content": "c"}])
        search._search_wikipedia = AsyncMock(return_value=[])

        out = _run(search.search("some query"))

        assert out["source"] == "duckduckgo"
        assert out["results"]
        search._search_wikipedia.assert_not_called()

    def test_search_reports_error_when_all_providers_fail(self):
        from genesis_protocol.integrations import key_free_search as kfs

        search = kfs.KeyFreeSearch()
        for name in ("_search_duckduckgo", "_search_duckduckgo_api",
                     "_search_google_news", "_search_wikipedia", "_search_bing"):
            setattr(search, name, AsyncMock(side_effect=RuntimeError("blocked")))

        out = _run(search.search("some query"))

        assert out["results"] == []
        assert "blocked" in out["error"]

    def test_nothing_is_invented_when_every_provider_is_empty(self):
        from genesis_protocol.integrations import key_free_search as kfs

        search = kfs.KeyFreeSearch()
        for name in ("_search_duckduckgo", "_search_duckduckgo_api",
                     "_search_google_news", "_search_wikipedia", "_search_bing"):
            setattr(search, name, AsyncMock(return_value=[]))

        out = _run(search.search("some query"))

        assert out["results"] == []
        assert "no results" in out["error"]


class TestFallbacks:
    """DuckDuckGo blocked this host with HTTP 202 on 2026-12-26, so every
    general query failed: "duckduckgo: HTTP 202; wikipedia: HTTP 429"."""

    def test_duckduckgo_202_is_named_a_challenge(self):
        from genesis_protocol.integrations.key_free_search import KeyFreeSearch

        search = KeyFreeSearch()
        search._client.post = AsyncMock(
            return_value=_FakeResponse(status_code=202, text="<html>DuckDuckGo</html>")
        )

        with pytest.raises(RuntimeError, match="202"):
            _run(search._search_duckduckgo("q", 5))

    def test_duckduckgo_api_parses_abstract_and_related_topics(self):
        from genesis_protocol.integrations.key_free_search import KeyFreeSearch

        payload = {
            "Heading": "Python",
            "AbstractText": "Python is a high-level programming language.",
            "AbstractURL": "https://en.wikipedia.org/wiki/Python_(programming_language)",
            "AbstractSource": "Wikipedia",
            "RelatedTopics": [
                {"Text": "Python syntax - The syntax of Python.",
                 "FirstURL": "https://example.com/syntax"},
                {"Name": "Libraries", "Topics": [
                    {"Text": "NumPy - Array library.",
                     "FirstURL": "https://example.com/numpy"},
                ]},
            ],
        }
        search = KeyFreeSearch()
        search._client.get = AsyncMock(return_value=_FakeResponse(payload=payload))

        results = _run(search._search_duckduckgo_api("python", 5))

        assert results[0]["content"].startswith("Python is a high-level")
        assert results[0]["url"].startswith("https://en.wikipedia.org/")
        assert [r["url"] for r in results[1:]] == [
            "https://example.com/syntax", "https://example.com/numpy"
        ]
        assert results[1]["title"] == "Python syntax"

    def test_bing_results_carry_the_real_destination(self):
        from genesis_protocol.integrations.key_free_search import KeyFreeSearch

        page = (
            '<li class="b_algo"><h2><a href="https://www.bing.com/ck/a?!&amp;p=x">'
            'Welcome to Python.org</a></h2>'
            '<p>The official home of the Python language.</p>'
            '<cite>https://www.python.org</cite></li>'
        )
        search = KeyFreeSearch()
        search._client.get = AsyncMock(return_value=_FakeResponse(text=page))

        results = _run(search._search_bing("python", 5))

        assert results[0]["title"] == "Welcome to Python.org"
        assert results[0]["content"] == "The official home of the Python language."
        assert results[0]["publisher_url"] == "https://www.python.org"

    def test_general_query_answers_when_duckduckgo_challenges_and_wikipedia_limits(self):
        from genesis_protocol.integrations import key_free_search as kfs

        search = kfs.KeyFreeSearch()
        search._search_duckduckgo = AsyncMock(
            side_effect=RuntimeError("HTTP 202 (anti-bot challenge)")
        )
        search._search_duckduckgo_api = AsyncMock(return_value=[])
        search._search_wikipedia = AsyncMock(side_effect=RuntimeError("HTTP 429"))
        search._search_bing = AsyncMock(return_value=[{
            "title": "Best laptops", "url": "https://example.com/laptops",
            "content": "Our picks.", "publisher_url": "https://example.com",
        }])

        out = _run(search.search("best laptop under 50000"))

        assert out["source"] == "bing"
        assert out["results"]
        assert out["results"][0]["url"] == "https://example.com/laptops"

    def test_entity_query_uses_the_duckduckgo_api_before_bing(self):
        from genesis_protocol.integrations import key_free_search as kfs

        search = kfs.KeyFreeSearch()
        search._search_duckduckgo = AsyncMock(
            side_effect=RuntimeError("HTTP 202 (anti-bot challenge)")
        )
        search._search_duckduckgo_api = AsyncMock(return_value=[{
            "title": "Python", "url": "https://en.wikipedia.org/wiki/Python",
            "content": "Python is a language.",
        }])
        search._search_bing = AsyncMock(
            side_effect=AssertionError("bing must not be reached")
        )

        out = _run(search.search("python programming language"))

        assert out["source"] == "duckduckgo_api"


class TestWebSearchTool:
    def _tool(self):
        from genesis_protocol.ai.tool_system import get_tool_system
        return get_tool_system()

    def test_uses_key_free_fallback_when_tavily_unconfigured(self):
        ts = self._tool()
        with patch(
            "genesis_protocol.integrations.tavily_integration.TavilyClient.is_configured",
            return_value=False,
        ), patch(
            "genesis_protocol.integrations.key_free_search.get_key_free_search"
        ) as mock_get:
            mock_get.return_value.search = AsyncMock(return_value={
                "results": [{"title": "T", "url": "u", "content": "c"}],
                "source": "duckduckgo",
            })
            result = _run(ts.execute_tool("web_search", {"query": "hello"}))

        assert result.success is True
        assert result.data["source"] == "duckduckgo"
        assert result.data["results"]

    def test_reports_failure_when_everything_fails(self):
        ts = self._tool()
        with patch(
            "genesis_protocol.integrations.tavily_integration.TavilyClient.is_configured",
            return_value=False,
        ), patch(
            "genesis_protocol.integrations.key_free_search.get_key_free_search"
        ) as mock_get:
            mock_get.return_value.search = AsyncMock(
                return_value={"results": [], "error": "all providers down"}
            )
            result = _run(ts.execute_tool("web_search", {"query": "hello"}))

        assert result.success is False
        assert "all providers down" in result.error

    def test_empty_query_is_rejected(self):
        ts = self._tool()
        result = _run(ts.execute_tool("web_search", {"query": ""}))

        assert result.success is False
        assert "No query" in result.error

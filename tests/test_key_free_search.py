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
        search._search_bing = AsyncMock(return_value=[])
        search._search_wikipedia = AsyncMock(return_value=[])

        out = _run(search.search("some query"))

        assert out["source"] == "duckduckgo"
        assert out["results"]
        search._search_bing.assert_not_called()
        search._search_wikipedia.assert_not_called()

    def test_search_falls_through_to_bing_when_duckduckgo_is_blocked(self):
        """DuckDuckGo answers a data-centre IP with a 202 challenge and no
        results, so a general query must still reach a real provider (Bing)."""
        from genesis_protocol.integrations import key_free_search as kfs

        search = kfs.KeyFreeSearch()
        search._search_duckduckgo = AsyncMock(
            side_effect=RuntimeError("HTTP 202")
        )
        search._search_bing = AsyncMock(
            return_value=[{"title": "Bing hit", "url": "https://e.example/1", "content": "c"}]
        )
        search._search_wikipedia = AsyncMock(return_value=[])

        out = _run(search.search("python asyncio tutorial"))

        assert out["source"] == "bing"
        assert out["results"][0]["title"] == "Bing hit"
        search._search_wikipedia.assert_not_called()

    def test_search_reports_error_when_all_providers_fail(self):
        from genesis_protocol.integrations import key_free_search as kfs

        search = kfs.KeyFreeSearch()
        search._search_duckduckgo = AsyncMock(side_effect=RuntimeError("blocked"))
        search._search_bing = AsyncMock(side_effect=RuntimeError("blocked"))
        search._search_wikipedia = AsyncMock(side_effect=RuntimeError("blocked"))

        out = _run(search.search("some query"))

        assert out["results"] == []
        assert "blocked" in out["error"]

    def test_bing_rss_is_parsed(self):
        from genesis_protocol.integrations.key_free_search import KeyFreeSearch

        rss = (
            "<item><title>Bing Hit</title><link>https://e.example/1</link>"
            "<description>Python asyncio &amp; await</description></item>"
        )
        search = KeyFreeSearch()
        search._client.get = AsyncMock(return_value=_FakeResponse(text=rss))

        results = _run(search._search_bing("q", 5))

        assert results[0]["title"] == "Bing Hit"
        assert results[0]["url"] == "https://e.example/1"
        assert results[0]["content"] == "Python asyncio & await"

    def test_wikipedia_uses_a_descriptive_user_agent(self):
        """Wikimedia throttles a generic browser UA with HTTP 429; the API
        policy requires a descriptive UA that names the client and a contact."""
        from genesis_protocol.integrations import key_free_search as kfs

        search = kfs.KeyFreeSearch()
        search._client.get = AsyncMock(
            return_value=_FakeResponse(payload={"query": {"search": []}})
        )

        _run(search._search_wikipedia("q", 5))

        headers = search._client.get.call_args.kwargs.get("headers") or {}
        ua = headers.get("User-Agent", "")
        assert "GenesisProtocol" in ua
        assert "http" in ua  # carries a contact URL, as the policy asks
        assert ua != kfs._UA["User-Agent"]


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


class TestRegistryWebSearchTool:
    """The registered ``web_search`` tool must run a real search.

    It used to send "provide 5 concise results" to a model through
    ``ProviderChain.generate``, a method that does not exist: the call crashed,
    and had it worked it would have invented the results instead of searching.
    """

    def _tool(self):
        from genesis_protocol.tools.tool_registry import get_tool_registry
        return get_tool_registry().get_tool("web_search")

    def test_returns_provider_results_not_model_text(self):
        tool = self._tool()
        with patch(
            "genesis_protocol.integrations.tavily_integration.TavilyClient.is_configured",
            return_value=False,
        ), patch(
            "genesis_protocol.integrations.key_free_search.get_key_free_search"
        ) as mock_get:
            mock_get.return_value.search = AsyncMock(return_value={
                "results": [{"title": "T", "url": "https://e.example/1", "content": "c"}],
                "source": "bing",
            })
            result = tool.execute(query="hello", limit=3)

        assert result["success"] is True
        assert result["source"] == "bing"
        assert result["results"][0]["url"] == "https://e.example/1"
        assert mock_get.return_value.search.call_args.kwargs["max_results"] == 3

    def test_reports_failure_instead_of_inventing_results(self):
        tool = self._tool()
        with patch(
            "genesis_protocol.integrations.tavily_integration.TavilyClient.is_configured",
            return_value=False,
        ), patch(
            "genesis_protocol.integrations.key_free_search.get_key_free_search"
        ) as mock_get:
            mock_get.return_value.search = AsyncMock(
                return_value={"results": [], "error": "all providers down"}
            )
            result = tool.execute(query="hello")

        assert result["success"] is False
        assert "all providers down" in result["error"]
        assert not result.get("results")

    def test_empty_query_is_rejected_without_a_search(self):
        tool = self._tool()
        with patch(
            "genesis_protocol.integrations.key_free_search.get_key_free_search"
        ) as mock_get:
            result = tool.execute(query="   ")

        assert result["success"] is False
        assert "No query" in result["error"]
        mock_get.assert_not_called()


class TestClientSurvivesEventLoops:
    def test_client_is_rebound_when_the_event_loop_changes(self):
        """The search singleton outlives loops, so its client must be rebound.

        ``_run_async`` and the Telegram webhook each build a short-lived loop;
        an AsyncClient is bound to the loop that first used it, so reusing one
        raised "Event loop is closed" and every provider fell through.
        """
        import genesis_protocol.integrations.key_free_search as kfs

        created = []

        class _FakeClient:
            def __init__(self, *args, **kwargs):
                created.append(self)
                self.is_closed = False
                self.get = AsyncMock(
                    return_value=_FakeResponse(payload={"query": {"search": []}})
                )
                self.post = AsyncMock(return_value=_FakeResponse(text=""))

            async def aclose(self):
                self.is_closed = True

        with patch.object(kfs.httpx, "AsyncClient", _FakeClient):
            search = kfs.KeyFreeSearch()
            _run(search._search_wikipedia("q", 5))
            assert len(created) == 1  # same client inside one loop
            _run(search._search_wikipedia("q", 5))
            assert len(created) == 2  # a new loop gets a new client

        assert search._client is created[-1]

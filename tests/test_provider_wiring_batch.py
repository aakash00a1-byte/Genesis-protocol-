"""Four things the live Space showed were wired wrongly.

1. The HuggingFace key is stored as HF_TOKEN, but the config read
   HUGGINGFACE_API_KEY, so the provider was silently unconfigured.
2. NVIDIA was switched off because its chat models answer with
   `content: null` and the text in `reasoning_content`; the reply looked empty.
3. `/api/identity` said "no credential configured" for a provider whose key was
   present but unusable, which pointed at the wrong problem.
4. The chat page could not make an image at all: only the API existed.
"""

from __future__ import annotations

import asyncio
import io
import json
import sys
import urllib.error
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

TEMPLATE = ROOT / "web" / "templates" / "chat.html"


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in ("HUGGINGFACE_API_KEY", "HUGGINGFACE_API_TOKEN", "HF_TOKEN",
                 "NVIDIA_API_KEY", "NVIDIA_MODEL", "GLUTEN_CHAT_PROVIDER"):
        monkeypatch.delenv(name, raising=False)
    yield


# --------------------------------------------------------------- HuggingFace

def _fresh_config(monkeypatch):
    """get_config() is a singleton; clear it so each env change is read."""
    import genesis_protocol.config as config_module

    monkeypatch.setattr(config_module, "_config", None, raising=False)
    return config_module.get_config()


def test_hf_token_is_accepted_as_the_huggingface_key(monkeypatch):
    monkeypatch.setenv("HF_TOKEN", "hf_space_token")
    assert _fresh_config(monkeypatch).huggingface.api_key == "hf_space_token"


def test_the_older_huggingface_names_still_win(monkeypatch):
    monkeypatch.setenv("HF_TOKEN", "hf_lowest")
    monkeypatch.setenv("HUGGINGFACE_API_TOKEN", "hf_middle")
    assert _fresh_config(monkeypatch).huggingface.api_key == "hf_middle"
    monkeypatch.setenv("HUGGINGFACE_API_KEY", "hf_highest")
    assert _fresh_config(monkeypatch).huggingface.api_key == "hf_highest"


# -------------------------------------------------------------------- NVIDIA

def test_nvidia_is_configured_by_a_key_and_a_default_model(monkeypatch):
    from genesis_protocol.ai.providers.openai_compatible import NvidiaProvider

    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-x")
    provider = NvidiaProvider()
    assert provider.is_configured() is True
    assert provider.get_default_model() == NvidiaProvider.DEFAULT_MODEL
    assert NvidiaProvider.DEFAULT_MODEL == "nvidia/nemotron-3.5-lightning-30b-a3b"


def test_nvidia_model_can_be_overridden(monkeypatch):
    from genesis_protocol.ai.providers.openai_compatible import NvidiaProvider

    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-x")
    monkeypatch.setenv("NVIDIA_MODEL", "nvidia/some-other-model")
    assert NvidiaProvider().get_default_model() == "nvidia/some-other-model"


def test_no_key_still_means_not_configured():
    from genesis_protocol.ai.providers.openai_compatible import NvidiaProvider

    assert NvidiaProvider().is_configured() is False


def test_a_null_content_reply_reads_reasoning_content(monkeypatch):
    """The NIM models answer this way; reading only content lost the answer."""
    from genesis_protocol.ai.providers.openai_compatible import NvidiaProvider
    from genesis_protocol.ai.providers.base_provider import AIRequest

    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-x")
    provider = NvidiaProvider()

    class FakeResponse:
        status_code = 200
        text = "{}"

        def json(self):
            return {"choices": [{"message": {"content": None,
                                             "reasoning_content": "namaste"},
                                 "finish_reason": "stop"}],
                    "model": provider.DEFAULT_MODEL,
                    "usage": {"total_tokens": 3}}

    class FakeClient:
        async def post(self, *args, **kwargs):
            return FakeResponse()

    import genesis_protocol.ai.providers.openai_compatible as compatible

    monkeypatch.setattr(compatible, "loop_safe_client",
                        lambda *args, **kwargs: FakeClient(), raising=True)
    result = asyncio.run(provider.generate(AIRequest(
        model=provider.DEFAULT_MODEL, messages=[{"role": "user", "content": "hi"}])))
    assert result.content == "namaste"


# ------------------------------------------------------------------ identity

def test_identity_names_the_real_problem(monkeypatch):
    from genesis_protocol.agentic import identity

    class KeyedProvider:
        ENV_VAR = "SOME_SERVICE_API_KEY"
        ENV_VARS = ()

        def is_configured(self):
            return False

        def get_default_model(self):
            return "m"

    class BareProvider:
        def is_configured(self):
            return False

        def get_default_model(self):
            return "m"

    class Chain:
        _providers = {"keyed": KeyedProvider(), "bare": BareProvider()}

    monkeypatch.setenv("SOME_SERVICE_API_KEY", "present")
    snapshot = {entry["name"]: entry for entry in identity._provider_snapshot(Chain())}
    assert "key is set" in snapshot["keyed"]["reason"]
    assert "SOME_SERVICE_API_KEY" in snapshot["keyed"]["reason"]
    assert snapshot["bare"]["reason"] == "no credential configured"


# ------------------------------------------------------------ chat provider

def test_a_preferred_provider_is_passed_to_the_chain(monkeypatch):
    from genesis_protocol.ai.agent import GenesisAgent
    from genesis_protocol.ai.provider_chain import AICallResult

    captured = {}

    class FakeChain:
        async def call(self, **kwargs):
            captured.update(kwargs)
            return AICallResult(success=False, error="stop here")

    agent = GenesisAgent.__new__(GenesisAgent)
    agent.provider_chain = FakeChain()
    agent._get_system_prompt = lambda user_id=0: "system"

    monkeypatch.setenv("GLUTEN_CHAT_PROVIDER", "openai")
    asyncio.run(agent._process_normal("hi", ""))
    assert captured["preferred_provider"] == "openai"

    captured.clear()
    monkeypatch.delenv("GLUTEN_CHAT_PROVIDER")
    asyncio.run(agent._process_normal("hi", ""))
    assert captured["preferred_provider"] is None


# --------------------------------------------------------------- chat page

def test_the_chat_page_can_generate_an_image():
    html = TEMPLATE.read_text()
    assert "api/image/generate" in html
    assert "IMAGE_COMMAND" in html
    assert "addImage" in html
    assert "imageBtn" in html


def test_the_image_path_handles_a_401_like_the_chat_path():
    html = TEMPLATE.read_text()
    image_block = html[html.index("async function sendImageRequest"):html.index("function addImage")]
    assert "res.status === 401" in image_block
    assert "window.location.href = '/login'" in image_block


def test_the_chat_page_still_has_no_hardcoded_model():
    html = TEMPLATE.read_text()
    for name in ("Groq", "LLama", "gemini-2.5", "gpt-4"):
        assert name not in html


# ------------------------------------------------------------- nvidia probe

def test_the_probe_asks_for_a_token_when_the_model_list_is_public(monkeypatch):
    from genesis_protocol.integrations import provider_probe

    calls = []

    class Ok:
        status = 200

        def read(self):
            return b'{"data": [{"id": "nvidia/nemotron-3.5-lightning-30b-a3b"}]}'

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def fake_urlopen(request, timeout=None):
        calls.append(request.full_url)
        if request.full_url.endswith("/chat/completions"):
            return Ok()
        return Ok()

    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-x")
    monkeypatch.setattr(provider_probe.urllib.request, "urlopen", fake_urlopen)
    report = provider_probe.probe("nvidia")
    assert any(url.endswith("/chat/completions") for url in calls)
    assert report["ok"] is True
    assert report["public"] is True


# ------------------------------------------------------------------ router

def test_huggingface_uses_the_router_because_the_old_host_is_gone(monkeypatch):
    """api-inference.huggingface.co no longer resolves; the router speaks OpenAI."""
    from genesis_protocol.ai.providers.huggingface_provider import HuggingFaceProvider
    from genesis_protocol.ai.providers.openai_compatible import OpenAICompatibleProvider

    monkeypatch.setenv("HF_TOKEN", "hf_x")
    provider = HuggingFaceProvider()
    assert isinstance(provider, OpenAICompatibleProvider)
    assert provider.BASE_URL == "https://router.huggingface.co/v1"
    assert provider.is_configured() is True
    assert "api-inference" not in provider.BASE_URL
    assert provider.get_default_model() == "meta-llama/Llama-3.3-70B-Instruct"


def test_the_huggingface_probe_asks_the_router_for_a_token(monkeypatch):
    from genesis_protocol.integrations import provider_probe

    class Ok:
        status = 200

        def read(self):
            return b'{"data": [{"id": "meta-llama/Llama-3.3-70B-Instruct"}]}'

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    seen = []

    def fake_urlopen(request, timeout=None):
        seen.append(request.full_url)
        return Ok()

    monkeypatch.setenv("HF_TOKEN", "hf_x")
    monkeypatch.setattr(provider_probe.urllib.request, "urlopen", fake_urlopen)
    report = provider_probe.probe("huggingface")
    assert report["ok"] is True
    assert report["reason"] == "the model answered"
    assert any(url.endswith("/chat/completions") and "router.huggingface.co" in url
               for url in seen)


def test_a_rejected_huggingface_key_is_reported_as_rejected(monkeypatch):
    from genesis_protocol.integrations import provider_probe

    class Ok:
        status = 200

        def read(self):
            return b'{"data": [{"id": "meta-llama/Llama-3.3-70B-Instruct"}]}'

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def fake_urlopen(request, timeout=None):
        if request.full_url.endswith("/chat/completions"):
            raise urllib.error.HTTPError(request.full_url, 401, "no", {}, io.BytesIO(b""))
        return Ok()

    monkeypatch.setenv("HF_TOKEN", "hf_bad")
    monkeypatch.setattr(provider_probe.urllib.request, "urlopen", fake_urlopen)
    report = provider_probe.probe("huggingface")
    assert report["ok"] is False
    assert "rejected" in report["reason"]


# ------------------------------------------------- provider selection (RE 2026-12-26)
# Reverse-engineering the live chain showed two silent traps: an explicit
# preference was ignored unless `model` was also given, and groq was forced to
# the end of every chain, so the primary could never be groq.

class _Fake:
    def __init__(self, name, fail=False, configured=True):
        self.name, self.fail, self._configured = name, fail, configured
        self.calls = 0

    def is_configured(self):
        return self._configured

    def should_use(self):
        return True

    def supports_model(self, model):
        return True

    def get_default_model(self):
        return f"{self.name}-default"

    def get_model_for(self, *args, **kwargs):
        return f"{self.name}-default"

    async def generate(self, request):
        self.calls += 1
        if self.fail:
            raise RuntimeError(f"{self.name} down")
        from genesis_protocol.ai.providers.base_provider import AIResponse

        return AIResponse(content=f"from {self.name}", provider=self.name,
                          model="m", tokens_used=1, latency_ms=1)


def _chain(providers):
    from genesis_protocol.ai.provider_chain import ProviderChain

    chain = ProviderChain()
    chain._providers = providers
    return chain


def test_a_preferred_provider_is_honoured_without_a_model():
    import asyncio

    chain = _chain({n: _Fake(n) for n in ("openai", "gemini", "groq")})
    result = asyncio.run(chain.call([{"role": "user", "content": "hi"}],
                                    user_input="hi", preferred_provider="groq"))

    assert result.success is True
    assert result.provider_used == "groq", "the caller asked for groq and did not get it"


def test_an_unusable_preference_is_reported_not_faked():
    import asyncio

    chain = _chain({"openai": _Fake("openai"), "groq": _Fake("groq", configured=False)})
    result = asyncio.run(chain.call([{"role": "user", "content": "hi"}],
                                    user_input="hi", preferred_provider="groq"))

    assert result.success is True, "a refused preference must still answer"
    assert result.provider_used == "openai"
    note = chain.get_request_log()[-1]["errors"][0]
    assert "preferred provider ignored: groq" in note


def test_an_unregistered_preference_is_reported():
    import asyncio

    chain = _chain({"openai": _Fake("openai"), "gemini": _Fake("gemini")})
    result = asyncio.run(chain.call([{"role": "user", "content": "hi"}],
                                    user_input="hi", preferred_provider="claude"))

    assert result.success is True
    assert "preferred provider ignored: claude" in chain.get_request_log()[-1]["errors"][0]


def test_groq_stays_last_without_displacing_the_primary():
    chain = _chain({n: _Fake(n) for n in ("openai", "gemini", "groq")})

    assert chain._get_fallback_chain("openai", ["openai", "gemini", "groq"]) == \
        ["openai", "gemini", "groq"], "groq is the final safety net"
    assert chain._get_fallback_chain("groq", ["openai", "gemini", "groq"])[0] == "groq", \
        "groq must not be demoted below providers nobody chose"


def test_fallback_still_works_when_the_chosen_provider_dies():
    import asyncio

    chain = _chain({"openai": _Fake("openai"), "gemini": _Fake("gemini"),
                    "groq": _Fake("groq", fail=True)})
    result = asyncio.run(chain.call([{"role": "user", "content": "hi"}],
                                    user_input="hi", preferred_provider="groq"))

    assert result.success is True
    assert result.provider_used == "openai"
    assert chain._providers["groq"].calls == 1


def test_a_newly_registered_provider_is_available():
    chain = _chain({"openai": _Fake("openai"), "mynewllm": _Fake("mynewllm")})

    available = chain.get_available_providers()

    assert "mynewllm" in available, "registration must be enough; _base_order is only priority"
    assert available[0] == "openai", "known providers keep their priority"


def test_a_rate_limit_opens_the_circuit_at_once(monkeypatch):
    """5 failures and a 60s retry let a dead free tier be hit on every request."""
    from genesis_protocol.ai.providers.groq_provider import GroqProvider

    provider = GroqProvider()
    provider.record_rate_limit("Groq rate limit exceeded (429)")

    assert provider.should_use() is False, "a rate-limited provider must be skipped"
    assert provider._recovery_timeout == provider.RATE_LIMIT_COOLDOWN
    assert provider.RATE_LIMIT_COOLDOWN >= 300, "free-tier quotas do not reset in a minute"


def test_the_env_pins_the_first_choice(monkeypatch):
    import asyncio

    monkeypatch.setenv("GENESIS_PRIMARY_PROVIDER", "groq")
    chain = _chain({n: _Fake(n) for n in ("openai", "gemini", "groq")})
    result = asyncio.run(chain.call([{"role": "user", "content": "hi"}], user_input="hi"))

    assert result.provider_used == "groq", "the owner's choice must beat static scoring"


def test_the_env_is_ignored_when_that_provider_cannot_run(monkeypatch):
    import asyncio

    monkeypatch.setenv("GENESIS_PRIMARY_PROVIDER", "groq")
    chain = _chain({"openai": _Fake("openai"), "groq": _Fake("groq", configured=False)})
    result = asyncio.run(chain.call([{"role": "user", "content": "hi"}], user_input="hi"))

    assert result.success is True
    assert result.provider_used == "openai"

"""Genesis Protocol - DeepSeek AI Provider

DeepSeek V3 and other DeepSeek models.
"""

import os
import logging
from typing import List
from genesis_protocol.ai.providers.base_provider import (
    BaseProvider,
    ProviderCapability,
    AIRequest,
    AIResponse,
)

logger = logging.getLogger("ai.providers.deepseek")


class DeepSeekProvider(BaseProvider):
    """DeepSeek AI provider."""

    def __init__(self):
        """Initialize DeepSeek provider."""
        super().__init__("deepseek")
        # The deployment secret is named DEEPSEEKAI_API_KEY; accept both so a
        # rename cannot silently leave the provider unconfigured.
        self.api_key = (os.environ.get("DEEPSEEK_API_KEY")
                        or os.environ.get("DEEPSEEKAI_API_KEY"))
        self.base_url = "https://api.deepseek.com/v1"
        # This key offers deepseek-flash and deepseek-v4-pro; deepseek-chat is
        # not served, and a model the key does not offer answers 404, which
        # reads like a bad key.
        self.default_model = os.environ.get("DEEPSEEK_MODEL", "deepseek-flash")

    async def generate(self, request: AIRequest) -> AIResponse:
        """Generate response using DeepSeek API."""
        import aiohttp
        import time

        start_time = time.time()

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        payload = {
            "model": request.model or self.default_model,
            "messages": request.messages,
            "temperature": request.temperature,
            "max_tokens": request.max_tokens,
        }

        if request.stream:
            payload["stream"] = True

        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(
                    f"{self.base_url}/chat/completions",
                    headers=headers,
                    json=payload,
                    timeout=aiohttp.ClientTimeout(total=120),
                ) as response:
                    if response.status != 200:
                        error_text = await response.text()
                        raise Exception(f"DeepSeek API error: {response.status} - {error_text}")

                    data = await response.json()

                    latency_ms = int((time.time() - start_time) * 1000)
                    tokens_used = data.get("usage", {}).get("total_tokens", 0)

                    content = data["choices"][0]["message"]["content"]

                    return AIResponse(
                        content=content,
                        provider="deepseek",
                        model=data.get("model", request.model),
                        tokens_used=tokens_used,
                        latency_ms=latency_ms,
                        cost_estimate=self._estimate_cost(tokens_used, request.model),
                        finish_reason=data["choices"][0].get("finish_reason"),
                        raw_response=data,
                    )

        except Exception as e:
            self.record_failure()
            logger.error(f"DeepSeek error: {e}")
            raise

    def is_configured(self) -> bool:
        """Check if DeepSeek is configured."""
        return bool(self.api_key)

    def get_capabilities(self) -> List[ProviderCapability]:
        """Get DeepSeek capabilities."""
        return [
            ProviderCapability.TEXT,
            ProviderCapability.FUNCTION_CALLING,
        ]

    def get_default_model(self) -> str:
        """Get default DeepSeek model."""
        return self.default_model

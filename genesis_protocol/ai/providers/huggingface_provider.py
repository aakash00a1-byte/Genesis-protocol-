"""Genesis Protocol - HuggingFace AI Provider.

HuggingFace retired the host this module was written against:
``api-inference.huggingface.co`` no longer resolves, so every call failed with a
connection error that reads like a bad key. Its replacement,
``router.huggingface.co/v1``, speaks the OpenAI chat shape, so this is now an
OpenAI-compatible provider rather than a hand-written text generator.
"""

import os

from genesis_protocol.ai.providers.openai_compatible import OpenAICompatibleProvider
from genesis_protocol.config import get_config


class HuggingFaceProvider(OpenAICompatibleProvider):
    """Open models served through the HuggingFace Inference Providers router."""

    ENV_VARS = ("HUGGINGFACE_API_KEY", "HUGGINGFACE_API_TOKEN", "HF_TOKEN")
    BASE_URL = "https://router.huggingface.co/v1"
    DEFAULT_MODEL = "meta-llama/Llama-3.3-70B-Instruct"

    def __init__(self):
        configured = get_config().huggingface.api_key
        key = configured or next(
            ((os.environ.get(name) or "").strip() for name in self.ENV_VARS
             if (os.environ.get(name) or "").strip()), "")
        super().__init__("huggingface", api_key=key,
                         default_model=os.environ.get("HF_MODEL", self.DEFAULT_MODEL))

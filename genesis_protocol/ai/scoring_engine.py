"""Genesis Protocol - Scoring Engine

Dynamic scoring-based model selection system.
Scores each model based on query intent and selects highest score.
"""

import re
import logging
from typing import Dict, List, Optional, Tuple
from dataclasses import dataclass, field
from datetime import datetime

logger = logging.getLogger("ai.scoring")

# The catalog below copies numbers from the vendors, so it rots. Every entry
# was checked on this date against the vendor's own models endpoint plus one real
# call (Google, Mistral, NVIDIA, OrcaRouter); where a vendor publishes no limits
# the entry says `data_source: "openrouter"`.
# `scripts/verify_model_catalog.py` re-runs that comparison on demand.
CATALOG_VERIFIED_ON = "2026-12-29"


def catalog_lookup(model_name: Optional[str]) -> Optional[Dict]:
    """Find the catalog entry for a model id as the vendors spell it.

    Runtime ids arrive decorated: ``openai/gpt-oss-120b`` from OpenRouter,
    ``claude-sonnet-4-5-20250929`` from Anthropic, ``claude-sonnet-4.5`` from an
    aggregator. The catalog stores one spelling per model, so a bare dict lookup
    reported "no data" for models that were sitting right there.
    """
    if not model_name:
        return None
    catalog = ScoringEngine.MODEL_CATALOG
    full = str(model_name).strip().lower()
    raw = full.rsplit("/", 1)[-1]
    # Some entries keep the vendor prefix because that is the id the router
    # uses (groq's `openai/gpt-oss-120b`, openrouter's `meta-llama/...`). Trying
    # the bare name first made those entries unreachable, which read as "no data"
    # for models that were sitting in the catalog.
    for form in (full, raw, raw.replace(".", "-")):
        for candidate in (form, re.sub(r"-\d{8}$", "", form), re.sub(r"-\d{4}-\d{2}-\d{2}$", "", form)):
            if candidate in catalog:
                return catalog[candidate]
    return None


@dataclass
class ModelScore:
    """Model with calculated score."""
    provider: str
    model_name: str
    score: float
    reasons: List[str] = field(default_factory=list)
    confidence: float = 1.0


@dataclass
class IntentAnalysis:
    """Analyzed query intent."""
    primary_intent: str
    sub_intents: List[str]
    complexity: float  # 0.0 to 1.0
    urgency: str  # 'high', 'medium', 'low'
    context_needed: bool
    tools_needed: List[str] = field(default_factory=list)


class ScoringEngine:
    """
    Dynamic scoring engine for model selection.
    
    Evaluates each model against query requirements and returns
    scored list of models. Highest score wins.
    """
    
    # Model capabilities and costs
    MODEL_CATALOG: Dict[str, Dict] = {
        # OpenAI
        "gpt-4o": {
            "provider": "openai",
            "capabilities": ["coding", "reasoning", "vision", "creative", "analysis"],
            "strengths": ["code_generation", "complex_reasoning", "creative_writing", "analysis"],
            "weaknesses": ["cost", "speed"],
            "context_window": 128000,
            "cost_tier": 3,  # 1=cheap, 3=expensive
            "speed_tier": 2,
            "max_tokens": 32000,
        },
        "gpt-4-turbo": {
            "provider": "openai",
            "capabilities": ["coding", "reasoning", "vision", "creative"],
            "strengths": ["code_generation", "reasoning", "creative"],
            "weaknesses": ["cost"],
            "context_window": 128000,
            "cost_tier": 2,
            "speed_tier": 2,
            "max_tokens": 16000,
        },
        "gpt-4o-mini": {
            "provider": "openai",
            "capabilities": ["coding", "reasoning", "fast"],
            "strengths": ["code_generation", "fast_responses", "cost_effective"],
            "weaknesses": ["complex_tasks"],
            "context_window": 128000,
            "cost_tier": 1,
            "speed_tier": 1,
            "max_tokens": 16000,
        },
        
        # Google Gemini
        "gpt-4.1-mini": {
            "provider": "openai",
            "capabilities": ["fast", "coding", "vision", "reasoning", "long_context"],
            "strengths": ["fast_responses", "cost_effective", "code_generation", "long_context"],
            "weaknesses": ["complex_reasoning"],
            "context_window": 1047576,
            "cost_tier": 1,
            "speed_tier": 1,
            "max_tokens": 32768,
            "pricing_usd_per_mtok": {"input": 0.40, "output": 1.60},
        },
        "gpt-4.1": {
            "provider": "openai",
            "capabilities": ["coding", "reasoning", "vision", "analysis", "long_context"],
            "strengths": ["code_generation", "complex_reasoning", "long_context"],
            "weaknesses": ["cost"],
            "context_window": 1047576,
            "cost_tier": 2,
            "speed_tier": 2,
            "max_tokens": 32768,
            "pricing_usd_per_mtok": {"input": 2.00, "output": 8.00},
        },
        "gpt-5": {
            "provider": "openai",
            "capabilities": ["reasoning", "coding", "vision", "analysis", "long_context"],
            "strengths": ["complex_reasoning", "code_generation", "analysis"],
            "weaknesses": ["cost"],
            "context_window": 400000,
            "cost_tier": 2,
            "speed_tier": 2,
            "max_tokens": 128000,
            "pricing_usd_per_mtok": {"input": 1.25, "output": 10.00},
        },

        # Google Gemini
        "gemini-flash-latest": {
            "provider": "gemini",
            "capabilities": ["fast", "reasoning", "vision", "long_context"],
            "strengths": ["fast_responses", "reasoning", "cost_effective", "long_context"],
            "weaknesses": ["creative_writing"],
            "context_window": 1048576,
            "cost_tier": 1,
            "speed_tier": 1,
            "max_tokens": 65536,
        },
        # gemini-2.5-pro is retired for this key: Google answers 404 "no longer
        # available to new users. Please update your code to use
        # models/gemini-3.8-flash". Verified 2026-12-29 against v1beta/models and
        # one real call; the limits are Google's own inputTokenLimit/outputTokenLimit.
        "gemini-3.8-flash": {
            "provider": "gemini",
            "capabilities": ["fast", "reasoning", "vision", "long_context", "analysis"],
            "strengths": ["long_context", "reasoning", "analysis", "fast_responses"],
            "weaknesses": ["creative_writing"],
            "context_window": 1048576,
            "cost_tier": 1,
            "speed_tier": 1,
            "max_tokens": 65536,
        },
        # Verified live 2026-12-19: answers with content (1M input, 64k output).
        # Google bills it as the cheap high-volume / coding model.
        "gemini-4-helium": {
            "provider": "gemini",
            "capabilities": ["fast", "coding", "reasoning", "long_context"],
            "strengths": ["fast_responses", "cost_effective", "code_generation", "long_context"],
            "weaknesses": ["creative_writing"],
            "context_window": 1048576,
            "cost_tier": 1,
            "speed_tier": 1,
            "max_tokens": 65536,
        },
        "gemini-2.5-flash": {
            "provider": "gemini",
            "capabilities": ["fast", "vision", "reasoning", "long_context"],
            "strengths": ["fast_responses", "cost_effective", "vision"],
            "weaknesses": ["creative_writing"],
            "context_window": 1048576,
            "cost_tier": 1,
            "speed_tier": 1,
            "max_tokens": 65536,
        },
        "gemini-3.5-flash": {
            "provider": "gemini",
            "capabilities": ["fast", "vision", "reasoning", "long_context"],
            "strengths": ["fast_responses", "long_context", "vision"],
            "weaknesses": ["complex_reasoning"],
            "context_window": 1048576,
            "cost_tier": 2,
            "speed_tier": 1,
            "max_tokens": 65536,
            "pricing_usd_per_mtok": {"input": 1.50, "output": 9.00},
        },
        "gemini-3.1-pro-preview": {
            "provider": "gemini",
            "capabilities": ["reasoning", "vision", "long_context", "analysis", "coding"],
            "strengths": ["complex_reasoning", "long_context", "analysis"],
            "weaknesses": ["speed", "cost"],
            "context_window": 1048576,
            "cost_tier": 2,
            "speed_tier": 2,
            "max_tokens": 65536,
            "pricing_usd_per_mtok": {"input": 2.00, "output": 12.00},
        },
        
        # Anthropic Claude
        "claude-sonnet-4-20250514": {
            "provider": "claude",
            "capabilities": ["creative", "reasoning", "coding", "analysis"],
            "strengths": ["creative_writing", "complex_reasoning", "analysis", "nuanced"],
            "weaknesses": ["speed"],
            "context_window": 200000,
            "cost_tier": 2,
            "speed_tier": 2,
            "max_tokens": 8192,
        },
        "claude-3-5-sonnet-20241022": {
            "provider": "claude",
            "capabilities": ["creative", "reasoning", "coding", "analysis"],
            "strengths": ["creative_writing", "reasoning", "coding"],
            "weaknesses": ["speed"],
            "context_window": 200000,
            "cost_tier": 2,
            "speed_tier": 2,
            "max_tokens": 8192,
        },
        "claude-3-haiku-20240307": {
            "provider": "claude",
            "capabilities": ["fast", "creative", "cost_effective"],
            "strengths": ["fast_responses", "creative", "cost_effective"],
            "weaknesses": ["complex_reasoning"],
            "context_window": 200000,
            "cost_tier": 1,
            "speed_tier": 1,
            "max_tokens": 4096,
        },
        "claude-sonnet-4-5": {
            "provider": "claude",
            "capabilities": ["creative", "reasoning", "coding", "analysis", "long_context"],
            "strengths": ["code_generation", "complex_reasoning", "creative_writing", "long_context"],
            "weaknesses": ["cost"],
            "context_window": 1000000,
            "cost_tier": 2,
            "speed_tier": 2,
            "max_tokens": 64000,
            "pricing_usd_per_mtok": {"input": 3.00, "output": 15.00},
        },
        "claude-opus-4-1": {
            "provider": "claude",
            "capabilities": ["reasoning", "coding", "analysis", "creative"],
            "strengths": ["complex_reasoning", "analysis", "nuanced"],
            "weaknesses": ["cost", "speed"],
            "context_window": 200000,
            "cost_tier": 3,
            "speed_tier": 3,
            "max_tokens": 32000,
            "pricing_usd_per_mtok": {"input": 15.00, "output": 75.00},
        },
        "claude-haiku-4-5": {
            "provider": "claude",
            "capabilities": ["fast", "reasoning", "coding", "cost_effective"],
            "strengths": ["fast_responses", "cost_effective", "code_generation"],
            "weaknesses": ["complex_reasoning"],
            "context_window": 200000,
            "cost_tier": 2,
            "speed_tier": 1,
            "max_tokens": 64000,
            "pricing_usd_per_mtok": {"input": 1.00, "output": 5.00},
        },
        # DeepSeek
        "deepseek-chat": {
            "provider": "deepseek",
            "capabilities": ["coding", "reasoning", "creative", "analysis"],
            "strengths": ["code_generation", "reasoning", "cost_effective"],
            "weaknesses": ["creative_writing"],
            "context_window": 64000,
            "cost_tier": 1,
            "speed_tier": 1,
            "max_tokens": 8192,
        },
        "deepseek-coder": {
            "provider": "deepseek",
            "capabilities": ["coding", "reasoning"],
            "strengths": ["code_generation", "debugging"],
            "weaknesses": ["creative_writing"],
            "context_window": 64000,
            "cost_tier": 1,
            "speed_tier": 1,
            "max_tokens": 8192,
        },
        # Mistral
        # Context from api.mistral.ai/v1/models (max_context_length 262144); the
        # entry used to understate it at 128000.
        "ministral-8b-latest": {
            "provider": "mistral",
            "capabilities": ["coding", "reasoning", "creative", "analysis"],
            "strengths": ["code_generation", "reasoning", "creative"],
            "weaknesses": ["cost"],
            "context_window": 262144,
            "cost_tier": 2,
            "speed_tier": 2,
            "max_tokens": 32000,
        },
        # Verified live 2026-12-19 against api.mistral.ai/v1/models + a real call.
        "ministral-14b-latest": {
            "provider": "mistral",
            "capabilities": ["coding", "reasoning", "vision", "fast"],
            "strengths": ["code_generation", "reasoning", "cost_effective"],
            "weaknesses": ["creative_writing"],
            "context_window": 262144,
            "cost_tier": 1,
            "speed_tier": 1,
            "max_tokens": 32000,
        },
        "codestral-latest": {
            "provider": "mistral",
            "capabilities": ["coding", "reasoning"],
            "strengths": ["code_generation", "debugging", "cost_effective"],
            "weaknesses": ["creative_writing", "vision"],
            "context_window": 256000,
            "cost_tier": 1,
            "speed_tier": 1,
            "max_tokens": 32000,
        },
        # mistral-large-4 was dropped on 2026-12-29: api.mistral.ai/v1/models no
        # longer offers it to this account and a real call answers 403
        # tier_not_allowed, which reads like a bad key. Do not add it back
        # without an id the vendor's own list contains.
        
        # Groq (Fast & Cheap)
        # Groq publishes CONTEXT WINDOW / MAX COMPLETION TOKENS per model
        # (console.groq.com/docs/models, re-read 2026-12-31); its /v1/models does
        # not, and the key here is refused there with 401 invalid_api_key, so the
        # table is the source. OpenRouter lists the same id at the same 131072.
        # gpt-oss-120b carried 32768/4096, the numbers in a model *name*.
        "openai/gpt-oss-120b": {
            "provider": "groq",
            "capabilities": ["fast", "reasoning", "coding", "cost_effective"],
            "strengths": ["fast_responses", "cost_effective", "reasoning", "coding"],
            "weaknesses": ["creative_writing", "nuanced_analysis"],
            "context_window": 131072,
            "cost_tier": 1,
            "speed_tier": 1,
            "max_tokens": 65536,
            "pricing_usd_per_mtok": {"input": 0.33, "output": 0.71},
        },
        # mixtral-8x7b-32768 was shut down on 03/20/25 (Groq's deprecations
        # page) and its own recommended replacement, mistral-saba-24b, is no
        # longer served either. gpt-oss-20b is the cheapest model Groq still
        # lists for a developer key and fills the same fast/cheap slot.
        "openai/gpt-oss-20b": {
            "provider": "groq",
            "capabilities": ["fast", "cost_effective", "reasoning"],
            "strengths": ["fast_responses", "cost_effective"],
            "weaknesses": ["complex_tasks", "creative"],
            "context_window": 131072,
            "cost_tier": 1,
            "speed_tier": 1,
            "max_tokens": 65536,
            "pricing_usd_per_mtok": {"input": 0.17, "output": 0.36},
        },
        # OpenRouter (multi-model gateway)
        "meta-llama/llama-3.3-70b-instruct": {
            "provider": "openrouter",
            "capabilities": ["reasoning", "coding", "analysis", "fast"],
            "strengths": ["reasoning", "code_generation", "cost_effective"],
            "weaknesses": ["vision"],
            "context_window": 131072,
            "cost_tier": 1,
            "speed_tier": 2,
            "max_tokens": 8192,
        },

        # Cerebras (fast inference)
        "gpt-oss-120b": {
            "provider": "cerebras",
            "capabilities": ["fast", "reasoning", "coding", "cost_effective"],
            "strengths": ["fast_responses", "reasoning", "code_generation"],
            "weaknesses": ["creative_writing"],
            "context_window": 131072,
            "cost_tier": 1,
            "speed_tier": 1,
            "max_tokens": 8192,
        },

        # NVIDIA NIM
        # meta/llama-3.2-90b-vision-instruct answers 410 Gone and is gone from
        # /v1/models; nemotron-3.5-super-vl replaced it on 2026-12-29 (real call
        # answered with content). NVIDIA's /models publishes no limits, so the
        # context window is OpenRouter's published top_provider figure.
        "nvidia/nemotron-3.5-super-vl-120b-a12b": {
            "provider": "nvidia",
            "capabilities": ["vision", "reasoning", "analysis"],
            "strengths": ["reasoning", "analysis", "vision"],
            "weaknesses": ["cost"],
            "context_window": 1048576,
            "cost_tier": 2,
            "speed_tier": 2,
            "data_source": "openrouter",
        },
        # Verified live 2026-12-28: listed on integrate.api.nvidia.com/v1/models
        # (context_window 1048576, model_type vlm) and answered a real call
        # (17*23 -> 391). Free-tier NIM; a thinking model, so it answers in
        # reasoning_content and took ~50s for one short reply.
        "qwen/qwen4-35b-a3b": {
            "provider": "nvidia",
            "capabilities": ["reasoning", "coding", "vision", "long_context"],
            "strengths": ["reasoning", "long_context", "vision"],
            "weaknesses": ["speed", "creative_writing"],
            "context_window": 1048576,
            "cost_tier": 1,
            "speed_tier": 3,
            "max_tokens": 8192,
        },

        # Verified live 2026-12-31: listed by integrate.api.nvidia.com/v1/models
        # and answered a real call through NvidiaProvider (17*23 -> 391,
        # finish_reason stop, 78 tokens, 1.6s). Thinking Machines' Inkling 2 Mini
        # is an open-weight (apache-2.0) 26.4B MoE released 2026-12-11. NVIDIA
        # publishes no limits for it, so the context window is the model's own
        # model_max_length and no output limit is recorded. Like the other NIM
        # thinking models it puts the text in reasoning_content with content
        # null, which the base provider reads.
        "thinkingmachines/inkling-2-mini": {
            "provider": "nvidia",
            "capabilities": ["reasoning", "vision", "long_context"],
            "strengths": ["reasoning", "long_context", "vision"],
            "context_window": 1048576,
            "cost_tier": 1,
            "speed_tier": 1,
        },

        # Free.ai
        "qwen7b": {
            "provider": "freeai",
            "capabilities": ["fast", "cost_effective"],
            "strengths": ["fast_responses", "cost_effective"],
            "weaknesses": ["complex_tasks"],
            "context_window": 32768,
            "cost_tier": 1,
            "speed_tier": 1,
            "max_tokens": 4096,
        },

        # Reached through an aggregator route, which does not speak for the
        # model: its max_completion_tokens changes with the route that answers,
        # so no output limit is recorded. Context and price are that route's own
        # figures (OpenRouter's ~deepseek/deepseek-flash-latest: 1048576 and
        # 0.30/1.20 per Mtok, re-read 2026-12-30). The entry used to carry
        # 0.01/0.06, which no source published. verify_model_catalog.py compares
        # only claude/openai/gemini, so this one is held by a test instead.
        "deepseek-flash": {
            "provider": "deepseek",
            "capabilities": ["fast", "coding", "long_context", "cost_effective"],
            "strengths": ["cost_effective", "fast_responses", "code_generation"],
            "weaknesses": ["complex_reasoning"],
            "context_window": 1048576,
            "cost_tier": 1,
            "speed_tier": 1,
            "data_source": "openrouter",
            "pricing_usd_per_mtok": {"input": 0.30, "output": 1.20},
        },
        # The id NVIDIA serves carries the nvidia/ prefix; the bare name answered
        # 404 on 2026-12-29 while this one answered with content.
        "nvidia/nemotron-3.5-lightning-30b-a3b": {
            "provider": "nvidia",
            "capabilities": ["fast", "reasoning", "long_context"],
            "strengths": ["fast_responses", "cost_effective", "long_context"],
            "weaknesses": ["creative_writing"],
            "context_window": 262144,
            "cost_tier": 1,
            "speed_tier": 1,
            "pricing_usd_per_mtok": {"input": 0.05, "output": 0.16},
        },

        # OrcaRouter
        # api.orcarouter.ai/v1/models is the router that actually serves it and
        # reports context_length 262144, not the 1024000 an aggregator listed.
        "qwen/qwen3.8-27b": {
            "provider": "orcarouter",
            "capabilities": ["reasoning", "coding", "long_context"],
            "strengths": ["reasoning", "code_generation", "long_context"],
            "weaknesses": ["cost"],
            "context_window": 262144,
            "pricing_usd_per_mtok": {"input": 0.33, "output": 2.40},
            "cost_tier": 2,
            "speed_tier": 2,
            "max_tokens": 8192,
        },
    }
    
    # Intent weights for scoring
    INTENT_WEIGHTS: Dict[str, Dict] = {
        "coding": {
            "gpt-4o": 0.95, "gpt-4-turbo": 0.90, "gpt-4o-mini": 0.75,
            "claude-3-5-sonnet-20241022": 0.85, "claude-sonnet-4-20250514": 0.90,
            "gemini-2.5-flash": 0.70, "gemini-flash-latest": 0.75,
            "gemini-4-helium": 0.88, "codestral-latest": 0.86, "ministral-14b-latest": 0.80,
            "openai/gpt-oss-120b": 0.80, "openai/gpt-oss-20b": 0.70,
        },
        "creative": {
            "claude-3-5-sonnet-20241022": 0.95, "claude-sonnet-4-20250514": 0.98,
            "gpt-4o": 0.90, "gpt-4-turbo": 0.85,
            "gemini-2.5-flash": 0.65, "gemini-flash-latest": 0.70,
            "openai/gpt-oss-120b": 0.60, "openai/gpt-oss-20b": 0.50,
        },
        "reasoning": {
            "gemini-4-helium": 0.88, "ministral-14b-latest": 0.84,
            "gemini-3.8-flash": 0.90, "gpt-4o": 0.90,
            "qwen/qwen4-35b-a3b": 0.72,
            "claude-3-5-sonnet-20241022": 0.88, "claude-sonnet-4-20250514": 0.92,
            "gemini-flash-latest": 0.85, "openai/gpt-oss-120b": 0.75,
        },
        "fast": {
            "gemini-flash-latest": 0.98, "gemini-2.5-flash": 0.95,
            "openai/gpt-oss-120b": 0.95, "openai/gpt-oss-20b": 0.90,
            "gpt-4o-mini": 0.85, "claude-3-haiku-20240307": 0.85,
            "gemini-4-helium": 0.97, "ministral-14b-latest": 0.88,
            "codestral-latest": 0.82, "deepseek-chat": 0.80,
        },
        "long_context": {
            "gemini-3.8-flash": 0.95, "gemini-flash-latest": 0.90,
            "claude-3-5-sonnet-20241022": 0.85, "claude-sonnet-4-20250514": 0.88,
            "gpt-4o": 0.80, "openai/gpt-oss-120b": 0.60,
        },
        "vision": {
            "gpt-4o": 0.95, "gemini-3.8-flash": 0.90, "gemini-2.5-flash": 0.90,
            "claude-3-5-sonnet-20241022": 0.85, "gemini-flash-latest": 0.88,
        },
        "analysis": {
            "claude-sonnet-4-20250514": 0.95, "gpt-4o": 0.92,
            "gemini-3.8-flash": 0.88, "claude-3-5-sonnet-20241022": 0.88,
            "gemini-flash-latest": 0.80, "openai/gpt-oss-120b": 0.70,
        },
    }
    
    # Simple query patterns for bypass
    SIMPLE_PATTERNS = [
        r'^(hi|hello|hey|namaste|hola)$',
        r'^(thanks|thank you|thx|dhanyavad)$',
        r'^(ok|okay|cool|nice|yeah|haan|nahi)$',
        r'^kya\s+haal\s+hai',
        r'^how\s+are\s+you',
        r'^what[\'\s]?s?up',
        r'^(bye|see\s+you|thanks\s+bye)$',
    ]
    
    def __init__(self):
        """Initialize scoring engine."""
        self.logger = logging.getLogger("ai.scoring")
        self._routing_log: List[Dict] = []
        self._claude_available = True  # Will be updated on first check
    
    def set_claude_availability(self, available: bool):
        """Update Claude availability status."""
        self._claude_available = available
        self.logger.info(f"Claude availability: {available}")
    
    def is_provider_available(self, provider: str, available_providers: List[str]) -> bool:
        """Check if provider is available."""
        return provider in available_providers
    
    def analyze_intent(self, query: str) -> IntentAnalysis:
        """
        Analyze query intent.
        
        Args:
            query: User query
            
        Returns:
            IntentAnalysis with detected intents
        """
        query_lower = query.lower()
        primary_intent = "general"
        sub_intents = []
        complexity = 0.5
        tools_needed = []
        
        # Detect coding intent
        coding_patterns = [
            r'\b(code|programming|python|javascript|java|c\+\+|rust|go|html|css)\b',
            r'\b(debug|function|class|api|sql|git|bug|error|algorithm)\b',
            r'\b(write|create|build|make)\s+(a\s+)?(code|program|script|function|app)\b',
            r'```\w*',  # Code blocks
        ]
        if any(re.search(p, query_lower) for p in coding_patterns):
            primary_intent = "coding"
            sub_intents.append("coding")
        
        # Detect creative intent
        creative_patterns = [
            r'\b(story|write|poem|song|creative|imagine|storytelling|narrative)\b',
            r'\b(brainstorm|ideas|generate|creative)\b',
            r'\b(essay|article|blog|content|marketing|copy)\b',
        ]
        if any(re.search(p, query_lower) for p in creative_patterns):
            if primary_intent == "coding":
                sub_intents.append("creative")
            else:
                primary_intent = "creative"
                sub_intents.append("creative")
        
        # Detect reasoning intent
        reasoning_patterns = [
            r'\b(explain|why|how|reason|logic|analyze|analyse|compare)\b',
            r'\b(what\s+is|define|meaning|understand|learn)\b',
            r'\b(because|therefore|since|hence|thus)\b',
        ]
        if any(re.search(p, query_lower) for p in reasoning_patterns):
            if primary_intent not in ["coding", "creative"]:
                primary_intent = "reasoning"
            sub_intents.append("reasoning")
        
        # Detect long context
        long_patterns = [
            r'\b(long|extended|detailed|comprehensive|thorough)\b',
            r'\b(summarize|summary|overview|document|paper|report)\b',
            r'\b(history|background|context|previous)\b',
        ]
        if any(re.search(p, query_lower) for p in long_patterns):
            sub_intents.append("long_context")
        
        # Detect vision
        vision_patterns = [
            r'\b(image|photo|picture|visual|see|look|analyze)\b',
            r'\b(describe|what\s+is\s+in)\b',
        ]
        if any(re.search(p, query_lower) for p in vision_patterns):
            sub_intents.append("vision")
        
        # Detect tools needed
        if any(kw in query_lower for kw in ["search", "find", "latest", "news", "current"]):
            tools_needed.append("web_search")
        if any(kw in query_lower for kw in ["remember", "recall", "past", "before"]):
            tools_needed.append("memory_recall")
        if any(kw in query_lower for kw in ["save", "remember this", "store"]):
            tools_needed.append("memory_store")
        
        # Calculate complexity
        complexity = min(1.0, len(query) / 500 + len(sub_intents) * 0.15)
        
        # Determine urgency
        urgency = "low"
        if any(kw in query_lower for kw in ["urgent", "asap", "immediately", "quick"]):
            urgency = "high"
        elif complexity > 0.7:
            urgency = "medium"
        
        return IntentAnalysis(
            primary_intent=primary_intent,
            sub_intents=sub_intents,
            complexity=complexity,
            urgency=urgency,
            context_needed=complexity > 0.6,
            tools_needed=tools_needed
        )
    
    def is_simple_query(self, query: str) -> bool:
        """Check if query is simple enough to bypass planning."""
        query_lower = query.lower().strip()
        return any(re.match(p, query_lower) for p in self.SIMPLE_PATTERNS)
    
    def score_models(self, query: str, intent: IntentAnalysis,
                     available_providers: List[str]) -> List[ModelScore]:
        """
        Score all available models for the query.
        
        Args:
            query: User query
            intent: Analyzed intent
            available_providers: List of configured provider names
            
        Returns:
            List of ModelScore sorted by score (highest first)
        """
        scores = []
        
        for model_name, model_info in self.MODEL_CATALOG.items():
            # Skip if provider not available
            if model_info["provider"] not in available_providers:
                continue
            
            # Handle Claude unavailability - redistribute weight
            if model_info["provider"] == "claude" and not self._claude_available:
                continue  # Skip Claude models entirely
            
            score = 0.0
            reasons = []
            
            # Base score from intent weights
            base_score = self.INTENT_WEIGHTS.get(intent.primary_intent, {}).get(model_name, 0.5)
            
            # If Claude not available, boost alternative models for creative tasks
            if not self._claude_available and intent.primary_intent == "creative":
                if model_info["provider"] == "openai":
                    base_score += 0.15  # Boost OpenAI for creative when Claude unavailable
                elif model_info["provider"] == "gemini":
                    base_score += 0.10
            
            score += base_score * 0.6  # 60% weight on intent match
            
            # Capability match bonus
            for capability in intent.sub_intents:
                if capability in model_info["capabilities"]:
                    score += 0.08
                    reasons.append(f"capable:{capability}")
            
            # Speed bonus for high urgency
            if intent.urgency == "high" and model_info["speed_tier"] == 1:
                score += 0.15
                reasons.append("fast_response")
            
            # Cost penalty for complex queries (prefer cheaper models)
            if intent.complexity < 0.4 and model_info["cost_tier"] == 1:
                score += 0.1
                reasons.append("cost_effective")
            
            # Context window check
            if "long_context" in intent.sub_intents:
                if model_info["context_window"] >= 1000000:
                    score += 0.1
                    reasons.append("long_context_support")
            
            # Creative bonus for creative tasks
            if intent.primary_intent == "creative":
                if "creative_writing" in model_info.get("strengths", []):
                    score += 0.12
                    reasons.append("creative_strength")
            
            # Normalize to 0-1 range
            score = min(1.0, score)
            
            scores.append(ModelScore(
                provider=model_info["provider"],
                model_name=model_name,
                score=score,
                reasons=reasons,
                confidence=min(1.0, len(reasons) * 0.1 + 0.5)
            ))
        
        # Sort by score (highest first)
        scores.sort(key=lambda x: x.score, reverse=True)
        
        return scores
    
    def select_model(self, query: str, available_providers: List[str]) -> Tuple[str, str, float, IntentAnalysis]:
        """
        Select best model using scoring engine.
        
        Args:
            query: User query
            available_providers: List of available providers
            
        Returns:
            Tuple of (provider, model_name, score, intent_analysis)
        """
        # Analyze intent
        intent = self.analyze_intent(query)
        
        # Check for simple query bypass
        if self.is_simple_query(query):
            # Use fastest model for simple queries
            fast_model = "gemini-flash-latest" if "gemini" in available_providers else "openai/gpt-oss-120b"
            self.logger.info(f"Simple query - bypassing planning, using {fast_model}")
            return ("gemini" if "gemini" in available_providers else "groq", fast_model, 0.95, intent)
        
        # Score all models
        scored_models = self.score_models(query, intent, available_providers)
        
        if not scored_models:
            # Fallback to Groq
            return ("groq", "openai/gpt-oss-120b", 0.5, intent)
        
        # Select best model
        best = scored_models[0]
        
        # Log selection
        self._log_routing(query, intent, best, scored_models[:3])
        
        return (best.provider, best.model_name, best.score, intent)
    
    def _log_routing(self, query: str, intent: IntentAnalysis, 
                     selected: ModelScore, alternatives: List[ModelScore]):
        """Log routing decision for analysis."""
        log_entry = {
            "timestamp": datetime.utcnow().isoformat(),
            "query": query[:100],
            "intent": intent.primary_intent,
            "complexity": intent.complexity,
            "selected_provider": selected.provider,
            "selected_model": selected.model_name,
            "selected_score": selected.score,
            "alternatives": [(a.provider, a.model_name, a.score) for a in alternatives],
        }
        self._routing_log.append(log_entry)
        self.logger.info(f"Routing: {selected.model_name} (score: {selected.score:.2f}) for {intent.primary_intent}")
    
    def get_fallback_chain(self, primary_model: str, available_providers: List[str]) -> List[str]:
        """
        Get fallback chain based on primary selection.
        
        Returns models in order: second best, third, Groq final fallback
        """
        scored = self.score_models("general query", 
                                   IntentAnalysis("general", [], 0.5, "low", False, []),
                                   available_providers)
        
        chain = []
        for model_score in scored:
            if model_score.model_name != primary_model:
                chain.append(model_score.model_name)
            if len(chain) >= 3:
                break
        
        # Ensure Groq is last fallback
        if "openai/gpt-oss-120b" not in chain:
            chain.append("openai/gpt-oss-120b")
        
        return chain
    
    def get_routing_history(self) -> List[Dict]:
        """Get routing history for analysis."""
        return self._routing_log
    
    def update_weights(self, model: str, success: bool, latency: float):
        """
        Update weights based on results (for future improvement).
        
        This would be called after each request to improve routing.
        """
        # Placeholder for learning-based updates
        self.logger.debug(f"Would update weights for {model}: success={success}, latency={latency}ms")


# Singleton
_scoring_engine: Optional[ScoringEngine] = None


def get_scoring_engine() -> ScoringEngine:
    """Get or create scoring engine singleton."""
    global _scoring_engine
    if _scoring_engine is None:
        _scoring_engine = ScoringEngine()
    return _scoring_engine
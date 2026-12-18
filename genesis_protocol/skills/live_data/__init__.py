"""
Live-data skills
================
Exact numbers from key-free providers. Search snippets rarely carry a
temperature or a rate, so a skill that answers those questions declares a
provider that returns the number directly.

Each skill declares one tool, implemented in
``genesis_protocol/tools/skill_tools.py`` on top of
``genesis_protocol/integrations/live_facts.py``, so the skill runner, the tool
registry and the chat path all read the same provider.
"""

from genesis_protocol.skills import Skill, SkillCategory

SKILLS = [
    Skill(
        name="live_weather",
        category=SkillCategory.SPECIALIZED,
        description="Exact current weather for a place (wttr.in)",
        tools=["weather"],
        version="1.0.0",
    ),
    Skill(
        name="live_exchange_rate",
        category=SkillCategory.SPECIALIZED,
        description="Exact reference exchange rate between two currencies (ECB via Frankfurter)",
        tools=["fx"],
        version="1.0.0",
    ),
    Skill(
        name="live_crypto_price",
        category=SkillCategory.SPECIALIZED,
        description="Exact crypto price in INR and USD (CoinGecko, Coinbase fallback)",
        tools=["crypto"],
        version="1.0.0",
    ),
]

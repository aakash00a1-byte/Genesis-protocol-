"""The roster, read from what is actually configured.

A hardcoded member list is a brochure: it names models that may not be
configured, or misses the one that is. So the roster is derived from
``agentic.identity.describe_runtime()``, which reports each provider with its
availability, its real model name and the reason it is unavailable. A provider
with no credential contributes no member, and a provider that is available but
cannot name its model contributes none either - a member without a model is not
an identity.

The import is local so this module stays importable without the provider stack
(the package promises it pulls in no network client at import time).
"""
from __future__ import annotations

from .members import SanghMember

#: What a configured chat model can actually do here. Deliberately narrow: the
#: Sangh never claims a capability it has not been given a path to.
MEMBER_CAPABILITIES = ("answer", "deliberate")


def roster_from_runtime(runtime: dict | None = None) -> list[SanghMember]:
    """One member per configured provider, with its real model name."""
    if runtime is None:
        from genesis_protocol.agentic.identity import describe_runtime

        runtime = describe_runtime()

    members: list[SanghMember] = []
    for provider in runtime.get("providers", []) or []:
        if not provider.get("available"):
            continue
        name = str(provider.get("name") or "").strip()
        model = str(provider.get("model") or "").strip()
        if not name or not model:
            continue
        members.append(SanghMember(
            id=f"{name}/{model}",
            provider=name,
            model=model,
            capabilities=list(MEMBER_CAPABILITIES),
        ))
    return members


def missing_providers(runtime: dict | None = None) -> list[dict]:
    """The providers that are not usable, with the reason the runtime gave."""
    if runtime is None:
        from genesis_protocol.agentic.identity import describe_runtime

        runtime = describe_runtime()
    return [
        {"name": provider.get("name"), "reason": provider.get("reason")}
        for provider in runtime.get("providers", []) or []
        if not provider.get("available")
    ]


__all__ = ["MEMBER_CAPABILITIES", "missing_providers", "roster_from_runtime"]

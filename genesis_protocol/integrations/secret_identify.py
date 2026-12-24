"""Work out which service a configured key belongs to, without revealing it.

A key added from a notepad is a key with an unknown owner: the name says nothing,
and guessing from the name wastes a deploy. The value never has to leave the
deployment to answer the question — ask the services themselves and report which
one accepts it.

The candidate list is fixed in this module, so this cannot be pointed at an
arbitrary host. Only status codes are reported; the value, its length and its
prefix are never returned.
"""

from __future__ import annotations

import os
import re
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Tuple

NAME_PATTERN = re.compile(r"^[A-Z][A-Z0-9_]{2,63}$")
SECRET_SUFFIXES = ("_KEY", "_TOKEN", "_SECRET")

# service: (url template, auth style). ``{key}`` is substituted into the URL for
# the two services that take a key in the URL; everyone else gets a header.
CANDIDATES: Dict[str, Tuple[str, str]] = {
    "groq": ("https://api.groq.com/openai/v1/models", "bearer"),
    "openai": ("https://api.openai.com/v1/models", "bearer"),
    "deepseek": ("https://api.deepseek.com/v1/models", "bearer"),
    "mistral": ("https://api.mistral.ai/v1/models", "bearer"),
    "cerebras": ("https://api.cerebras.ai/v1/models", "bearer"),
    "nvidia": ("https://integrate.api.nvidia.com/v1/models", "bearer"),
    "openrouter": ("https://openrouter.ai/api/v1/auth/key", "bearer"),
    "orcarouter": ("https://api.orcarouter.ai/v1/models", "bearer"),
    "freeai": ("https://api.free.ai/v1/models", "bearer"),
    "pollinations": ("https://gen.pollinations.ai/image/models", "bearer"),
    "huggingface": ("https://huggingface.co/api/whoami-v2", "bearer"),
    "ngrok": ("https://api.ngrok.com/endpoints?limit=1", "bearer"),
    "cloudflare": ("https://api.cloudflare.com/client/v4/user/tokens/verify", "bearer"),
    "anthropic": ("https://api.anthropic.com/v1/models", "anthropic"),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/models?key={key}", "url"),
    "telegram": ("https://api.telegram.org/bot{key}/getMe", "url"),
}

OWNER_ONLY_HINT = "ask an owner to run this"


def is_testable_name(name: str) -> bool:
    """Only a configured, secret-shaped name may be probed."""
    return bool(NAME_PATTERN.match(name or "")) and name.endswith(SECRET_SUFFIXES)


def _attempt(service: str, key: str, timeout: float) -> Dict[str, Any]:
    template, style = CANDIDATES[service]
    url = template.replace("{key}", key) if style == "url" else template
    headers = {"Accept": "application/json"}
    if style == "bearer":
        headers["Authorization"] = f"Bearer {key}"
    elif style == "anthropic":
        headers["x-api-key"] = key
        headers["anthropic-version"] = "2023-06-01"
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return {"service": service, "status": response.status, "outcome": "accepted"}
    except urllib.error.HTTPError as exc:
        outcome = "rejected" if exc.code in (401, 403) else f"http {exc.code}"
        return {"service": service, "status": exc.code, "outcome": outcome}
    except Exception:  # noqa: BLE001 - an unreachable host is an answer too
        return {"service": service, "status": None, "outcome": "unreachable"}


def identify(env_name: str, timeout: float = 8.0) -> Dict[str, Any]:
    """Report which candidate service accepts the key in ``env_name``."""
    name = (env_name or "").strip()
    report: Dict[str, Any] = {"env": name, "present": False, "testable": False,
                              "verdict": "unknown", "accepted": [], "rejected": [],
                              "unreachable": 0, "reason": ""}
    if not is_testable_name(name):
        report["reason"] = "only a name like NAME_API_KEY or NAME_TOKEN can be checked"
        return report
    value = (os.environ.get(name) or "").strip()
    if not value:
        report["reason"] = "that name is not set on this deployment"
        return report
    report["present"] = True
    report["testable"] = True

    with ThreadPoolExecutor(max_workers=8) as pool:
        results: List[Dict[str, Any]] = list(pool.map(
            lambda service: _attempt(service, value, timeout), CANDIDATES))

    report["accepted"] = [r["service"] for r in results if r["outcome"] == "accepted"]
    report["rejected"] = [r["service"] for r in results if r["outcome"] == "rejected"]
    report["unreachable"] = sum(1 for r in results if r["outcome"] == "unreachable")
    if len(report["accepted"]) == 1:
        report["verdict"] = report["accepted"][0]
        report["reason"] = f"{report['verdict']} accepted the key"
    elif len(report["accepted"]) > 1:
        report["verdict"] = "ambiguous"
        report["reason"] = "several services accepted this key: " + ", ".join(report["accepted"])
    elif report["rejected"]:
        report["reason"] = ("no service accepted it; %d rejected it, so it is either "
                            "expired or from a service not in the list" % len(report["rejected"]))
    else:
        report["reason"] = "no service could be reached from this host"
    return report


def identify_all(names: Optional[List[str]] = None, timeout: float = 8.0) -> List[Dict[str, Any]]:
    targets = names or [key for key in sorted(os.environ) if is_testable_name(key)]
    return [identify(name, timeout=timeout) for name in targets]

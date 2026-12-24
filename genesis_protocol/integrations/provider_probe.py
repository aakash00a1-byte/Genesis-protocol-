"""Prove that a cloud LLM key works, instead of trusting that it exists.

The voice feature taught this the hard way: ``api_key and "configured"`` looked
healthy while every call failed. This module asks each provider for its own model
list, which is cheap, spends no tokens, and distinguishes the three failures that
all look alike from the outside:

* a rejected key (401),
* a billing/credit wall (402/429),
* a key that works but cannot reach the host.
"""

from __future__ import annotations

import json
import logging
import secrets
import os
import urllib.error
import urllib.request
from typing import Any, Dict, Optional

LOG = logging.getLogger("gluten.providers")

PROVIDERS = {
    "openai": {
        "env": ("OPENAI_API_KEY",),
        "models_url": "https://api.openai.com/v1/models",
        "model_env": ("OPENAI_MODEL",),
        "default_model": "gpt-4.1-mini",
    },
    "orcarouter": {
        "env": ("ORCAROUTER_API_KEY", "GEVEN_API_KEY"),
        "models_url": "https://api.orcarouter.ai/v1/models",
        "model_env": ("ORCAROUTER_MODEL",),
        "default_model": "qwen/qwen3.8-27b",
    },
    "nvidia": {
        "env": ("NVIDIA_API_KEY",),
        "models_url": "https://integrate.api.nvidia.com/v1/models",
        # The model list is public here, so the only honest probe is a real call.
        "chat_url": "https://integrate.api.nvidia.com/v1/chat/completions",
        "model_env": ("NVIDIA_MODEL",),
        "default_model": "nvidia/nemotron-3.5-lightning-30b-a3b",
    },
    "huggingface": {
        "env": ("HUGGINGFACE_API_KEY", "HUGGINGFACE_API_TOKEN", "HF_TOKEN"),
        # whoami proves the token; it does not list models. Whether a model can be
        # served is a separate question, so the real inference endpoint answers it.
        "models_url": "https://huggingface.co/api/whoami-v2",
        "auth_only": True,
        "inference_url": "https://api-inference.huggingface.co/models/{model}",
        "model_env": ("HF_MODEL",),
        "default_model": "meta-llama/Llama-3.1-70B-Instruct",
    },
    "deepseek": {
        "env": ("DEEPSEEK_API_KEY", "DEEPSEEKAI_API_KEY"),
        "models_url": "https://api.deepseek.com/v1/models",
        "model_env": ("DEEPSEEK_MODEL",),
        "default_model": "deepseek-flash",
    },
}


def api_key(provider: str, env_name: Optional[str] = None) -> str:
    names = (env_name,) if env_name else PROVIDERS.get(provider, {}).get("env", ())
    for name in names:
        value = (os.environ.get(name) or "").strip()
        if value:
            return value
    return ""


def configured_model(provider: str) -> str:
    spec = PROVIDERS.get(provider, {})
    for name in spec.get("model_env", ()):
        value = (os.environ.get(name) or "").strip()
        if value:
            return value
    return spec.get("default_model", "")


def _reason(status: int) -> str:
    if status == 401:
        return "the provider rejected the key"
    if status == 402:
        return "the account is out of credits"
    if status == 404:
        return "the endpoint does not exist for this key"
    if status == 429:
        return "the provider is rate limiting"
    return f"the provider answered HTTP {status}"


def _completion_ok(spec: Dict[str, Any], key: str, model: str, timeout: float) -> Dict[str, Any]:
    """Ask for one token. The only way to verify a provider whose list is public."""
    payload = {"model": model, "messages": [{"role": "user", "content": "hi"}], "max_tokens": 1}
    request = urllib.request.Request(
        spec["chat_url"], data=json.dumps(payload).encode(), method="POST",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                 "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return {"ok": True, "reason": "the model answered", "status": response.status}
    except urllib.error.HTTPError as exc:
        return {"ok": False, "reason": _reason(exc.code), "status": exc.code}
    except Exception as exc:  # noqa: BLE001
        LOG.warning("%s completion probe failed: %s: %s", provider_name(spec), type(exc).__name__, exc)
        return {"ok": False, "reason": "the provider is unreachable", "status": None}


def _inference_ok(spec: Dict[str, Any], key: str, model: str, timeout: float) -> Dict[str, Any]:
    """One token from the real inference endpoint: the only proof it can answer."""
    url = spec["inference_url"].replace("{model}", model)
    payload = {"inputs": "hi", "parameters": {"max_new_tokens": 1}}
    request = urllib.request.Request(
        url, data=json.dumps(payload).encode(), method="POST",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                 "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=max(timeout, 30.0)) as response:
            return {"ok": True, "reason": "the model answered", "status": response.status}
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 404):
            return {"ok": False, "status": exc.code,
                    "reason": "the token is valid but this model is not served on the inference API"}
        return {"ok": False, "reason": _reason(exc.code), "status": exc.code}
    except Exception as exc:  # noqa: BLE001
        LOG.warning("huggingface inference probe failed: %s: %s", type(exc).__name__, exc)
        return {"ok": False, "reason": "the inference endpoint is unreachable", "status": None}


def provider_name(spec: Dict[str, Any]) -> str:
    return spec.get("name", "provider")


def probe(provider: str, timeout: float = 15.0, env_name: Optional[str] = None) -> Dict[str, Any]:
    """Return {provider, configured, ok, reason, models, model}. Never raises."""
    spec = PROVIDERS.get(provider)
    if not spec:
        return {"provider": provider, "configured": False, "ok": False,
                "reason": "unknown provider", "models": [], "model": ""}
    key = api_key(provider, env_name)
    report: Dict[str, Any] = {"provider": provider, "env_name": env_name or "",
                              "configured": bool(key), "ok": False,
                              "reason": "", "models": [], "model": configured_model(provider)}
    if not key:
        report["reason"] = "no key is configured"
        return report
    def _fetch(candidate: str) -> Optional[bytes]:
        request = urllib.request.Request(spec["models_url"],
                                         headers={"Authorization": f"Bearer {candidate}",
                                                  "Accept": "application/json"})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read()

    try:
        body = json.loads(_fetch(key) or b"{}")
    except urllib.error.HTTPError as exc:
        report["reason"] = _reason(exc.code)
        return report
    except Exception as exc:  # noqa: BLE001 - unreachable host is a real answer
        LOG.warning("%s probe failed: %s: %s", provider, type(exc).__name__, exc)
        report["reason"] = "the provider is unreachable"
        return report

    if spec.get("auth_only"):
        report["ok"] = True
        report["reason"] = "the token is valid"
        if spec.get("inference_url"):
            verdict = _inference_ok(spec, key, report["model"], timeout)
            report.update({"ok": verdict["ok"], "reason": verdict["reason"],
                           "model_available": verdict["ok"]})
        return report

    # A model list that also answers for a certainly-invalid key proves nothing
    # about our key (OrcaRouter, NVIDIA, Free.ai and Pollinations all do this).
    try:
        _fetch("invalid-key-" + secrets.token_hex(8))
    except urllib.error.HTTPError:
        pass
    except Exception:  # noqa: BLE001
        pass
    else:
        report["public"] = True
        if spec.get("chat_url"):
            # A public model list proves nothing, so ask for a real token.
            verdict = _completion_ok({**spec, "name": provider}, key, report["model"], timeout)
            report.update({"ok": verdict["ok"], "reason": verdict["reason"],
                           "model_available": verdict["ok"]})
            return report
        report["reason"] = "this endpoint serves its model list to anyone, so it cannot verify the key"
        return report

    entries = body.get("data") if isinstance(body, dict) else body
    models = sorted({str(entry.get("id")) for entry in (entries or []) if isinstance(entry, dict) and entry.get("id")})
    report["models"] = models
    report["ok"] = bool(models)
    if not models:
        report["reason"] = "the provider returned no models"
        return report
    chosen = report["model"]
    if chosen and chosen not in models:
        report["reason"] = f"the configured model {chosen} is not offered by this key"
        report["model_available"] = False
    else:
        report["reason"] = f"{len(models)} models available"
        report["model_available"] = True
    return report


def probe_all(timeout: float = 15.0) -> Dict[str, Any]:
    """Effective key per provider, plus a per-name verdict when a provider has several."""
    reports: Dict[str, Any] = {}
    for name, spec in PROVIDERS.items():
        report = probe(name, timeout=timeout)
        configured = [env for env in spec["env"] if (os.environ.get(env) or "").strip()]
        if len(configured) > 1:
            report["keys"] = {env: probe(name, timeout=timeout, env_name=env)["ok"] for env in configured}
        reports[name] = report
    return reports

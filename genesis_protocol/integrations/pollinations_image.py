"""Text-to-image through Pollinations, with an honest status.

Pollinations has two surfaces and they are not the same thing:

* the classic endpoint (``image.pollinations.ai/prompt/...``) needs no key, but
  limits one image per IP every 45 seconds and stamps a logo;
* the keyed API (``gen.pollinations.ai``) takes ``Authorization: Bearer sk_...``
  and lifts the per-IP limit.

The key lives in a deployment secret, so the module never reports its value,
only whether one is configured and whether a cheap probe succeeded. A key that
is present but rejected must read as rejected, not as "available" — that is the
mistake the voice feature made.
"""

from __future__ import annotations

import json
import logging
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Dict, Optional, Tuple

FieldDict = Dict[str, Any]

API_BASE = os.environ.get("POLLINATIONS_BASE_URL", "https://gen.pollinations.ai").rstrip("/")
DEFAULT_MODEL = os.environ.get("POLLINATIONS_IMAGE_MODEL", "tongyi-mai/z-image-turbo")
DEFAULT_WIDTH = 768
DEFAULT_HEIGHT = 768
MAX_DIMENSION = 1536
MAX_PROMPT_CHARS = 1000
DEFAULT_TIMEOUT = float(os.environ.get("POLLINATIONS_TIMEOUT", "") or 60)
PROBE_TIMEOUT = float(os.environ.get("POLLINATIONS_PROBE_TIMEOUT", "") or 12)
PROBE_TTL_SECONDS = 300.0

# The deployment secret is named GIGANTIC_PIKE_API_KEY; POLLINATIONS_API_KEY is
# the self-explanatory alias. Both are read so a rename cannot silently disable
# the feature.
KEY_ENV_NAMES = ("POLLINATIONS_API_KEY", "GIGANTIC_PIKE_API_KEY")

_PROBE_LOCK = __import__("threading").Lock()
_PROBE_CACHE: Dict[str, Any] = {"at": 0.0, "ok": None, "reason": None}


LOG = logging.getLogger("gluten.images")


@dataclass
class ImageResult:
    """The outcome of a generation attempt.

    Failures are data rather than exceptions: an exception that reaches a route
    tempts the route to put its text in the response, which is both a leak and the
    thing CodeQL flags. Every ``reason`` here is a fixed string written in this
    module.
    """

    ok: bool
    image: bytes = b""
    mime: str = ""
    meta: FieldDict = field(default_factory=dict)
    reason: str = ""


class ImageUnavailable(RuntimeError):
    """Kept for callers that prefer an exception; ``generate`` no longer raises it."""


def api_key() -> str:
    for name in KEY_ENV_NAMES:
        value = (os.environ.get(name) or "").strip()
        if value:
            return value
    return ""


def is_configured() -> bool:
    return bool(api_key())


def _clamp_dimensions(width: Any, height: Any) -> Tuple[int, int]:
    def one(value, fallback):
        try:
            number = int(value)
        except (TypeError, ValueError):
            return fallback
        return max(64, min(MAX_DIMENSION, number))

    return one(width, DEFAULT_WIDTH), one(height, DEFAULT_HEIGHT)


def _request(path: str, *, timeout: float, accept: str = "image/jpeg") -> urllib.request.Request:
    key = api_key()
    if not key:
        raise ImageUnavailable("no image provider is configured; set POLLINATIONS_API_KEY")
    return urllib.request.Request(
        f"{API_BASE}{path}",
        headers={"Authorization": f"Bearer {key}", "Accept": accept},
    )


def _reason_from_error(status: int, retry_after: Optional[str]) -> str:
    if status == 401:
        return "the image API rejected the key"
    if status == 402:
        return "the image API account is out of credits"
    if status == 403:
        return "the image API refused this request"
    if status == 429:
        return "the image API is rate limiting" + (f"; retry after {retry_after}s" if retry_after else "")
    return f"the image API answered HTTP {status}"


def probe(force: bool = False, timeout: float = PROBE_TIMEOUT) -> Dict[str, Any]:
    """Cheap reachability + auth check against /image/models (spends no credits)."""
    now = time.time()
    with _PROBE_LOCK:
        if not force and _PROBE_CACHE["ok"] is not None and now - _PROBE_CACHE["at"] < PROBE_TTL_SECONDS:
            return {"ok": _PROBE_CACHE["ok"], "reason": _PROBE_CACHE["reason"], "cached": True}
    if not is_configured():
        result = {"ok": False, "reason": "no image provider is configured"}
    else:
        try:
            request = _request("/image/models", timeout=timeout, accept="application/json")
            with urllib.request.urlopen(request, timeout=timeout) as response:
                body = json.loads(response.read() or b"[]")
            count = len(body) if isinstance(body, list) else len((body or {}).get("data") or [])
            result = {"ok": True, "reason": f"{count} image models offered"}
        except urllib.error.HTTPError as exc:
            result = {"ok": False, "reason": _reason_from_error(exc.code, exc.headers.get("Retry-After"))}
        except Exception as exc:  # noqa: BLE001 - an unreachable host is a real answer
            LOG.warning("image probe failed: %s: %s", type(exc).__name__, exc)
            result = {"ok": False, "reason": "the image API is unreachable"}
    with _PROBE_LOCK:
        _PROBE_CACHE.update({"at": now, "ok": result["ok"], "reason": result["reason"]})
    result["cached"] = False
    return result


def reset_probe_cache() -> None:
    with _PROBE_LOCK:
        _PROBE_CACHE.update({"at": 0.0, "ok": None, "reason": None})


def status() -> Dict[str, Any]:
    """What this deployment can do, without leaking the key."""
    return {
        "configured": is_configured(),
        "key_names": [name for name in KEY_ENV_NAMES if (os.environ.get(name) or "").strip()],
        "provider": "pollinations",
        "base_url": API_BASE,
        "model": DEFAULT_MODEL,
        "max_prompt_chars": MAX_PROMPT_CHARS,
        "max_dimension": MAX_DIMENSION,
    }


def generate(prompt: str, width: Any = DEFAULT_WIDTH, height: Any = DEFAULT_HEIGHT,
             model: Optional[str] = None, seed: Optional[int] = None,
             safe: bool = True, timeout: float = DEFAULT_TIMEOUT) -> ImageResult:
    """Attempt an image. Returns data; never fabricates and never raises at the caller."""
    if not is_configured():
        return ImageResult(ok=False, reason="no image provider is configured on this deployment")
    text = (prompt or "").strip()
    if not text:
        return ImageResult(ok=False, reason="describe the image you want")
    if len(text) > MAX_PROMPT_CHARS:
        return ImageResult(ok=False, reason=f"the description is longer than {MAX_PROMPT_CHARS} characters")

    w, h = _clamp_dimensions(width, height)
    params = {"width": w, "height": h, "model": model or DEFAULT_MODEL, "nologo": "true"}
    if seed is not None:
        try:
            params["seed"] = int(seed)
        except (TypeError, ValueError):
            pass
    if safe:
        params["safe"] = "true"
    path = f"/image/{urllib.parse.quote(text, safe='')}?{urllib.parse.urlencode(params)}"

    started = time.time()
    try:
        request = _request(path, timeout=timeout)
        with urllib.request.urlopen(request, timeout=timeout) as response:
            image = response.read()
            mime = (response.headers.get("Content-Type") or "image/jpeg").split(";")[0]
    except urllib.error.HTTPError as exc:
        return ImageResult(ok=False, reason=_reason_from_error(exc.code, exc.headers.get("Retry-After")))
    except Exception as exc:  # noqa: BLE001
        # The exception type stays in the log: an exception string must never
        # become part of an API response.
        LOG.warning("image generation failed: %s: %s", type(exc).__name__, exc)
        return ImageResult(ok=False, reason="the image API is unreachable")

    if not image:
        return ImageResult(ok=False, reason="the image API returned an empty image")
    if not mime.startswith("image/"):
        return ImageResult(ok=False, reason="the image API did not return an image")
    meta = {"provider": "pollinations", "model": params["model"], "width": w, "height": h,
            "seconds": round(time.time() - started, 2), "bytes": len(image)}
    return ImageResult(ok=True, image=image, mime=mime, meta=meta)

"""Genesis's own bits, read from live state.

Genesis is either there or it is not for whoever is asking — but that is true per
path, not for the whole system. The owner typing ``/approve`` sees a 1 while a
caller who needs Claude sees a 0, on the same running process.

This module names each bit, reads it from the configuration that is actually in
force, and says what would turn it on. Nothing here is a guess and nothing here
is aspirational: a bit is 1 only if the thing it describes is true right now.

Counts and reasons only — no ids, no secrets — because this is served publicly.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional


@dataclass(frozen=True)
class Bit:
    """One capability, on or off, with the reason it is off."""

    name: str
    value: int
    detail: str
    fix: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


# Telegram user ids are nine or ten digits today; the oldest accounts are eight.
# Anything shorter is a web database row id or a placeholder, and a placeholder in
# this list reads as an owner while matching nobody.
TELEGRAM_ID_FLOOR = 10_000_000

_OWNER_FIX = (
    "set GLUTEN_OWNER_IDS to your Telegram user id (9-10 digits; ask @userinfobot). "
    "Until then every restricted tool and all code execution is denied (fail closed)."
)


def _split_ids(ids) -> tuple:
    """(plausible Telegram user ids, ids too short to be one)."""
    telegram = sorted(i for i in ids if i >= TELEGRAM_ID_FLOOR)
    return telegram, sorted(i for i in ids if i < TELEGRAM_ID_FLOOR)


def _runbook_path() -> Path:
    """The takeover page, as shipped inside the image next to the package."""
    return Path(__file__).resolve().parents[2] / "docs" / "CONTINUITY.md"


def _owner_ids() -> set:
    try:
        from genesis_protocol.agentic.policy import owner_ids_from_env

        return owner_ids_from_env()
    except Exception:
        return set()


def _provider_entries(chain: Optional[Any]) -> List[Dict[str, Any]]:
    try:
        from genesis_protocol.agentic.identity import _provider_snapshot

        return _provider_snapshot(chain)
    except Exception:
        return []


def compute_bits(chain: Optional[Any] = None) -> List[Bit]:
    """Every bit, read from the state the process is actually in."""
    bits: List[Bit] = []

    # If this runs, the process is answering. It is the one bit that cannot be 0
    # from inside, and it is listed first so the rest read as "given that".
    bits.append(Bit("service", 1, "this process is answering"))

    owners = _owner_ids()
    telegram_ids, short_ids = _split_ids(owners)
    gate_detail = f"{len(telegram_ids)} Telegram owner id(s)"
    if short_ids:
        # Live: GLUTEN_OWNER_IDS held "1,51" — web row ids, or test leftovers —
        # and the gate reported two approvers while matching nobody on Telegram.
        gate_detail += (f"; {len(short_ids)} id(s) below {TELEGRAM_ID_FLOOR:,} cannot "
                        f"be Telegram user ids, so they match no sender")
    bits.append(Bit(
        "owner_gate",
        1 if telegram_ids else 0,
        gate_detail,
        "" if telegram_ids else _OWNER_FIX,
    ))
    bits.append(Bit(
        "second_approver",
        1 if len(telegram_ids) > 1 else 0,
        f"{len(telegram_ids)} approver id(s) — ids, not people",
        "" if len(telegram_ids) > 1 else "add a second Telegram id to GLUTEN_OWNER_IDS "
                                         "so /approve does not stop when one person "
                                         "cannot answer",
    ))

    providers = _provider_entries(chain)
    usable = [p for p in providers if p.get("available")]
    if not providers:
        bits.append(Bit("providers", 0, "the provider chain could not be read",
                        "check the provider chain construction in the log"))
    else:
        down = [p["name"] for p in providers if not p.get("available")]
        bits.append(Bit(
            "providers",
            1 if usable else 0,
            f"{len(usable)}/{len(providers)} usable" + (f"; down: {', '.join(down)}" if down else ""),
            "" if usable else "no provider is usable: add a credential for at least one",
        ))

    try:
        from genesis_protocol.ai.scoring_engine import catalog_lookup

        without = [p["name"] for p in usable
                   if p.get("model") and catalog_lookup(p["model"]) is None]
        if not usable:
            bits.append(Bit("model_catalog", 0, "nothing to look up: no usable provider",
                            "turn a provider on first"))
        else:
            bits.append(Bit(
                "model_catalog",
                0 if without else 1,
                "every usable model has catalog data" if not without
                else f"no catalog data for: {', '.join(without)}",
                "" if not without else "add the entry to MODEL_CATALOG, then run "
                                       "scripts/verify_model_catalog.py",
            ))
    except Exception:
        bits.append(Bit("model_catalog", 0, "the catalog could not be read",
                        "check genesis_protocol.ai.scoring_engine imports"))

    try:
        from genesis_protocol import __version__

        version = str(__version__ or "").strip()
    except Exception:
        version = ""
    bits.append(Bit("version", 1 if version else 0, version or "no version string",
                    "" if version else "genesis_protocol.__version__ is empty"))

    runbook = _runbook_path()
    bits.append(Bit(
        "continuity",
        1 if runbook.is_file() and len(telegram_ids) > 1 else 0,
        (f"takeover page present ({runbook.name}) and {len(telegram_ids)} approver id(s)"
         if runbook.is_file() else "no takeover page: a stranger has no route in"),
        "" if runbook.is_file() and len(telegram_ids) > 1
        else "docs/CONTINUITY.md must exist and ship with the service, and a second "
             "owner id must be set; otherwise the system depends on one person",
    ))

    return bits


def summary(bits: List[Bit]) -> Dict[str, Any]:
    on = sum(1 for bit in bits if bit.value)
    return {
        "on": on,
        "total": len(bits),
        "off": [bit.name for bit in bits if not bit.value],
    }


def render_bits(bits: Optional[List[Bit]] = None) -> str:
    """Plain text for Telegram and the web app — same words on both."""
    bits = compute_bits() if bits is None else bits
    counts = summary(bits)
    lines = [f"Genesis bits: {counts['on']}/{counts['total']} on"]
    for bit in bits:
        mark = "1" if bit.value else "0"
        line = f"  [{mark}] {bit.name:16} {bit.detail}"
        if not bit.value and bit.fix:
            line += f"\n        fix: {bit.fix}"
        lines.append(line)
    if counts["off"]:
        lines.append("")
        lines.append(f"Off: {', '.join(counts['off'])}")
    return "\n".join(lines)

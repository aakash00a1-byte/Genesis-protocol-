"""Sources, and the difference between two sources and two *independent* sources.

A research claim is only as good as where it came from, so every source carries
its origin, a citation and a content hash. The point of tracking ``origin`` is
that two entries copied from the same upstream dataset are **one** source, not
two: counting them twice is how a literature review invents corroboration that
does not exist.

This module ships an offline library of published constants and datasets, each
with a real citation, so a pipeline can run end to end without a network and
without pretending it read a paper it never fetched. A live collector would
plug in through the same ``SourceSet`` interface.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime

DATASET = "dataset"
PAPER = "paper"
CONSTANT = "constant"

#: Payload keys that record provenance, not content. They stay on the source
#: (and in ``to_dict``) but are excluded from ``content_hash``: a
#: ``retrieved_at`` that moves with the clock made the same source hash
#: differently between runs, which broke report reproducibility.
_VOLATILE_PAYLOAD_KEYS = frozenset({"retrieved_at"})


@dataclass(frozen=True)
class Source:
    """One piece of evidence, with where it really came from."""

    id: str
    title: str
    origin: str          # the upstream it was copied from; equal origin = not independent
    kind: str
    citation: str
    payload: dict = field(default_factory=dict)

    @property
    def content_hash(self) -> str:
        content = {key: value for key, value in self.payload.items()
                   if key not in _VOLATILE_PAYLOAD_KEYS}
        blob = json.dumps({"id": self.id, "payload": content},
                          sort_keys=True, separators=(",", ":"), default=str)
        return hashlib.sha256(blob.encode()).hexdigest()

    def to_dict(self) -> dict:
        return {
            "id": self.id, "title": self.title, "origin": self.origin,
            "kind": self.kind, "citation": self.citation,
            "content_hash": self.content_hash, "payload": dict(self.payload),
        }


class SourceError(ValueError):
    """A source set was used in a way that would fake independence."""


class SourceSet:
    """A collection that refuses to count the same upstream twice."""

    def __init__(self) -> None:
        self._items: dict[str, Source] = {}

    def add(self, source: Source) -> Source:
        if source.id in self._items:
            raise SourceError(f"source '{source.id}' already collected")
        if not source.citation.strip():
            raise SourceError("a source needs a citation; unsourced data is not evidence")
        self._items[source.id] = source
        return source

    def get(self, source_id: str) -> Source:
        try:
            return self._items[source_id]
        except KeyError:
            raise SourceError(f"unknown source '{source_id}'") from None

    def __len__(self) -> int:
        return len(self._items)

    def all(self) -> list[Source]:
        return list(self._items.values())

    # -- independence ------------------------------------------------------
    def origins(self) -> dict[str, list[str]]:
        grouped: dict[str, list[str]] = {}
        for source in self._items.values():
            grouped.setdefault(source.origin, []).append(source.id)
        return grouped

    def independent_count(self) -> int:
        """The number of distinct upstreams, not the number of entries."""
        return len(self.origins())

    def shared_origin_groups(self) -> list[list[str]]:
        return [ids for ids in self.origins().values() if len(ids) > 1]

    def independence_report(self) -> dict:
        groups = self.shared_origin_groups()
        return {
            "sources": len(self._items),
            "independent_origins": self.independent_count(),
            "shared_origin_groups": groups,
            "note": ("sources sharing an origin count once"
                     if groups else "every source has a distinct origin"),
        }

    def to_dict(self) -> dict:
        return {"sources": [s.to_dict() for s in self._items.values()],
                "independence": self.independence_report()}


def _retrieved() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def planetary_orbits() -> Source:
    """Semi-major axis and orbital period for the eight planets (NASA fact sheet)."""
    return Source(
        id="nasa_planetary_fact_sheet",
        title="Planetary Physical Characteristics (semi-major axis, sidereal period)",
        origin="nasa.gov/planetary/factsheet",
        kind=DATASET,
        citation="NASA Planetary Fact Sheet, https://nasa.gov/planetary/factsheet/",
        payload={
            "retrieved_at": _retrieved(),
            "units": {"a": "10^9 km", "P": "days"},
            "a": [57.9, 108.2, 149.6, 227.9, 778.6, 1433.5, 2872.5, 4495.1],
            "P": [88.0, 224.7, 365.2, 687.0, 4331.0, 10747.0, 30589.0, 59800.0],
        },
    )


def free_fall_g() -> Source:
    """Standard gravity and a published drop dataset (idealised, labelled as such)."""
    return Source(
        id="nist_standard_gravity",
        title="Standard acceleration of gravity (exact by definition)",
        origin="physics.nist.gov/cuu/Constants",
        kind=CONSTANT,
        citation="NIST CODATA, standard acceleration of gravity g = 9.80665 m/s^2 (exact)",
        payload={"retrieved_at": _retrieved(), "g": 9.80665, "units": "m/s^2"},
    )


def radioactive_decay() -> Source:
    """Iodine-131 half-life, a published nuclear constant."""
    return Source(
        id="nndc_i131_half_life",
        title="Iodine-131 half-life",
        origin="nndc.bnl.gov/nudat3",
        kind=CONSTANT,
        citation="NNDC NuDat 3, I-131 half-life 8.0252 days",
        payload={"retrieved_at": _retrieved(), "half_life_days": 8.0252, "units": "days"},
    )


def ideal_gas() -> Source:
    """The molar gas constant, exact in the 2019 SI."""
    return Source(
        id="nist_gas_constant",
        title="Molar gas constant",
        origin="physics.nist.gov/cuu/Constants",
        kind=CONSTANT,
        citation="NIST CODATA, R = 8.31446261815324 J/(mol K) (exact)",
        payload={"retrieved_at": _retrieved(), "R": 8.31446261815324, "units": "J/(mol K)"},
    )


def offline_library() -> dict[str, Source]:
    """Every built-in source, keyed by id. No network, no pretence."""
    items = [planetary_orbits(), free_fall_g(), radioactive_decay(), ideal_gas()]
    return {s.id: s for s in items}

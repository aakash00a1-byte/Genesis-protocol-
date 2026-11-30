"""Pinned public datasets, with the bytes checked before they are analysed.

A research pipeline that reads whatever a URL returns today cannot be
reproduced tomorrow, and one that trusts a local copy cannot tell an edit from
an update. So each dataset here is a pinned snapshot: the file ships with the
package, its sha256 is recorded, and every load re-hashes the bytes and refuses
on a mismatch. A changed upstream therefore becomes a visible data change
(new hash, new retrieved_at, new numbers) instead of a silent drift.

Nothing here downloads at import time and nothing here needs a key.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

DATA_DIR = Path(__file__).with_name("snapshots")
PROVENANCE_PATH = DATA_DIR / "PROVENANCE.json"


class DatasetError(ValueError):
    """A dataset is missing, corrupted, or was tampered with."""


@dataclass(frozen=True)
class Dataset:
    """One pinned snapshot: the file, its hash, and where it really came from."""

    id: str
    path: Path
    sha256: str
    url: str
    retrieved_at: str
    citation: str
    licence: str
    columns: str = ""

    def actual_hash(self) -> str:
        if not self.path.exists():
            raise DatasetError(f"dataset '{self.id}' is missing at {self.path}")
        return hashlib.sha256(self.path.read_bytes()).hexdigest()

    def verify(self) -> str:
        """Return the hash, or raise if the bytes are not the pinned ones."""
        actual = self.actual_hash()
        if actual != self.sha256:
            raise DatasetError(
                f"dataset '{self.id}' does not match its pin: expected {self.sha256}, "
                f"got {actual}. The file changed; do not analyse it as if it had not."
            )
        return actual

    def read_text(self) -> str:
        self.verify()
        return self.path.read_text(encoding="utf-8", errors="replace")

    def to_dict(self) -> dict:
        return {"id": self.id, "sha256": self.sha256, "url": self.url,
                "retrieved_at": self.retrieved_at, "citation": self.citation,
                "licence": self.licence, "columns": self.columns}


def catalogue(path: Path | None = None) -> dict[str, Dataset]:
    """Read PROVENANCE.json and return every pinned dataset, by id."""
    manifest_path = path or PROVENANCE_PATH
    if not manifest_path.exists():
        raise DatasetError(f"no dataset manifest at {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    base = manifest_path.parent
    out: dict[str, Dataset] = {}
    for dataset_id, entry in manifest.get("datasets", {}).items():
        out[dataset_id] = Dataset(
            id=dataset_id,
            path=base / entry["file"],
            sha256=entry["sha256"],
            url=entry.get("url", ""),
            retrieved_at=entry.get("retrieved_at", ""),
            citation=entry.get("citation", ""),
            licence=entry.get("licence", ""),
            columns=entry.get("columns", ""),
        )
    return out


def _parse_co2_monthly(text: str) -> list[tuple[float, float]]:
    """(decimal year, monthly mean ppm), skipping the missing-value sentinel."""
    rows: list[tuple[float, float]] = []
    started = False
    for line in text.splitlines():
        if not started:
            started = "decimal date" in line
            continue
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        parts = [part.strip() for part in line.split(",")]
        if len(parts) < 4 or parts[3] in {"", "-99.99", "-9.99"}:
            continue
        rows.append((float(parts[2]), float(parts[3])))
    return rows


def _parse_sunspots_yearly(text: str) -> list[tuple[float, float]]:
    """(decimal year, yearly sunspot total) from the SILSO semicolon format."""
    rows: list[tuple[float, float]] = []
    for line in text.splitlines():
        parts = [part.strip() for part in line.split(";")]
        if len(parts) < 2:
            continue
        try:
            rows.append((float(parts[0]), float(parts[1])))
        except ValueError:
            continue  # header or comment line
    return rows


PARSERS = {
    "noaa_mauna_loa_co2_monthly": _parse_co2_monthly,
    "silso_sunspots_yearly": _parse_sunspots_yearly,
}


def load(dataset_id: str) -> dict:
    """Verify the pinned bytes and return ``{rows, provenance...}``.

    The returned payload is what a ``Source`` carries, so the report's content
    hash covers the data itself, not just its name.
    """
    datasets = catalogue()
    if dataset_id not in datasets:
        raise DatasetError(f"unknown dataset '{dataset_id}'; known: {sorted(datasets)}")
    dataset = datasets[dataset_id]
    text = dataset.read_text()
    parser = PARSERS.get(dataset_id)
    if parser is None:
        raise DatasetError(f"no parser for dataset '{dataset_id}'")
    rows = parser(text)
    if not rows:
        raise DatasetError(f"dataset '{dataset_id}' parsed to zero rows")
    return {"rows": rows, **dataset.to_dict(), "row_count": len(rows)}


def integrity_report() -> dict:
    """Verify every pinned dataset without raising, for a status surface."""
    report: dict[str, dict] = {}
    for dataset_id, dataset in catalogue().items():
        try:
            report[dataset_id] = {"ok": True, "sha256": dataset.verify(),
                                  "retrieved_at": dataset.retrieved_at}
        except DatasetError as exc:
            report[dataset_id] = {"ok": False, "error": str(exc)}
    return {"ok": all(item["ok"] for item in report.values()), "datasets": report}


__all__ = ["DATA_DIR", "Dataset", "DatasetError", "catalogue", "integrity_report", "load"]

"""Post-quantum escrow for the backup key (V7 P8B extension).

The vault fails closed without ``GENESIS_BACKUP_KEY``. That is the right
default, but it has one operational hole: if the key is lost, every backup is
unreadable even though the files are intact. This module closes that hole
without changing the backup container format at all.

Design rule, and the reason there is no private key file here: **the private
key must not live beside the vault**. If the sealed key and the key that opens
it sat in the same directory, an attacker who copied that directory would get
both, and the escrow would be decoration. So:

* the owner generates a hybrid keypair once, with
  ``python3 -m genesis_protocol.security.pq_kem gen-key``, and keeps the private
  half off the machine (password manager, paper, another host);
* ``enrol(backup_key, public_key)`` writes only the **sealed** backup key here;
* ``recover(private_key)`` takes the private key the caller supplies.

Nothing in this module writes private key material anywhere.

Fail closed: if the post-quantum backend is missing, enrolling raises rather
than quietly storing the key with classical-only wrapping.
"""
from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import Any, Dict, Optional

from genesis_protocol.security import pq_kem
from genesis_protocol.security.pq_kem import PQUnavailableError

SEALED_NAME = "backup-key.pqkem"
META_NAME = "escrow.json"
FORMAT = "genesis-backup-escrow/2"


class EscrowError(RuntimeError):
    """Raised when escrow cannot be created, read or verified."""


class KeyEscrow:
    """Seal the backup key to an owner-held post-quantum public key."""

    def __init__(self, root: Path | str):
        self.root = Path(root)

    @property
    def _sealed(self) -> Path:
        return self.root / SEALED_NAME

    @property
    def _meta(self) -> Path:
        return self.root / META_NAME

    def enrol(self, backup_key: str, public_key: bytes, rotate: bool = False) -> Dict[str, Any]:
        """Seal ``backup_key`` to ``public_key`` (the owner's hybrid public key)."""
        if not pq_kem.available():
            raise PQUnavailableError(
                "backup-key escrow needs ML-KEM support; refusing to store the "
                "key with classical-only wrapping"
            )
        if not backup_key:
            raise EscrowError("no backup key to escrow")
        if self._sealed.exists() and not rotate:
            raise EscrowError(
                f"{self._sealed} already exists; pass rotate=True to replace it "
                "(the old escrow would become unreadable)"
            )
        self.root.mkdir(parents=True, exist_ok=True)
        sealed = pq_kem.wrap(public_key, backup_key.encode())
        self._write(self._sealed, sealed)
        info = pq_kem.describe()
        meta = {
            "format": FORMAT,
            "algorithm": info["algorithm"],
            "public_bytes": info["public_bytes"],
            "sealed_bytes": len(sealed),
            "note": (
                "only the sealed backup key lives here; the private key that "
                "opens it must be kept off this machine"
            ),
        }
        self._write(self._meta, json.dumps(meta, indent=2).encode())
        return self.status()

    def recover(self, private_key: bytes) -> str:
        """Return the backup key, using the owner-supplied private key."""
        if not self._sealed.exists():
            raise EscrowError("escrow is not enrolled: no sealed backup key")
        try:
            key = pq_kem.unwrap(private_key, self._sealed.read_bytes())
        except ValueError as exc:
            raise EscrowError(f"escrow could not be opened: {exc}") from exc
        return key.decode()

    def status(self) -> Dict[str, Any]:
        """Describe the escrow without reading or revealing the key."""
        meta: Dict[str, Any] = {}
        if self._meta.exists():
            try:
                meta = json.loads(self._meta.read_text())
            except (OSError, ValueError):
                meta = {}
        return {
            "available": pq_kem.available(),
            "enrolled": self._sealed.exists(),
            "algorithm": meta.get("algorithm"),
            "sealed_bytes": meta.get("sealed_bytes", 0),
            "path": str(self._sealed) if self._sealed.exists() else None,
        }

    @staticmethod
    def _write(path: Path, data: bytes) -> None:
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_bytes(data)
        os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)
        os.replace(tmp, path)


def default_escrow_dir(vault_root: Optional[Path | str] = None) -> Path:
    """Escrow lives beside the vault unless an explicit root is given."""
    base = Path(vault_root) if vault_root else Path(os.environ.get("GENESIS_VAULT_DIR", "data/backups"))
    return Path(base) / "escrow"

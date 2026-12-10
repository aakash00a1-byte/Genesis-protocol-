"""Post-quantum escrow for the backup key (V7 P8B extension).

The vault fails closed without ``GENESIS_BACKUP_KEY``. That is the right
default, but it has one operational hole: if the key is lost, every backup is
unreadable even though the files are intact. This module closes that hole
without changing the backup container format at all.

It writes two files next to the vault:

* ``owner-private.pqkem`` - the owner's hybrid (X25519 + ML-KEM-768) private
  key, mode 0600. This is the *only* copy that can open the escrow; losing it
  loses the escrow, exactly like losing a paper key.
* ``backup-key.pqkem`` - the backup key, sealed to the owner's public key.

The plaintext backup key is never written anywhere. Restoring the escrow needs
the private key *file*, so an attacker who reads the escrow directory alone
gets nothing usable.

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

PRIVATE_NAME = "owner-private.pqkem"
PUBLIC_NAME = "owner-public.pqkem"
SEALED_NAME = "backup-key.pqkem"
META_NAME = "escrow.json"
FORMAT = "genesis-backup-escrow/1"


class EscrowError(RuntimeError):
    """Raised when escrow cannot be created, read or verified."""


class KeyEscrow:
    """Seal the backup key to an owner-held post-quantum keypair."""

    def __init__(self, root: Path | str):
        self.root = Path(root)

    # -- paths ---------------------------------------------------------
    @property
    def _private(self) -> Path:
        return self.root / PRIVATE_NAME

    @property
    def _public(self) -> Path:
        return self.root / PUBLIC_NAME

    @property
    def _sealed(self) -> Path:
        return self.root / SEALED_NAME

    @property
    def _meta(self) -> Path:
        return self.root / META_NAME

    # -- operations ----------------------------------------------------
    def enrol(self, backup_key: str, rotate: bool = False) -> Dict[str, Any]:
        """Create the keypair and seal ``backup_key`` to it."""
        if not pq_kem.available():
            raise PQUnavailableError(
                "backup-key escrow needs ML-KEM support; refusing to store the "
                "key with classical-only wrapping"
            )
        if not backup_key:
            raise EscrowError("no backup key to escrow")
        if self._private.exists() and not rotate:
            raise EscrowError(
                f"{self._private} already exists; pass rotate=True to replace it "
                "(the old escrow would become unreadable)"
            )
        self.root.mkdir(parents=True, exist_ok=True)
        pair = pq_kem.generate()
        self._write(self._private, pair.private, secret=True)
        self._write(self._public, pair.public)
        sealed = pq_kem.wrap(pair.public, backup_key.encode())
        self._write(self._sealed, sealed)
        meta = {
            "format": FORMAT,
            "algorithm": pq_kem.describe()["algorithm"],
            "public_bytes": len(pair.public),
            "private_bytes": len(pair.private),
            "sealed_bytes": len(sealed),
            "note": "the plaintext backup key is not stored in this directory",
        }
        self._write(self._meta, json.dumps(meta, indent=2).encode())
        return self.status()

    def recover(self) -> str:
        """Return the backup key, using the owner's private key file."""
        if not self._private.exists() or not self._sealed.exists():
            raise EscrowError("escrow is not enrolled: no private key or sealed blob")
        try:
            key = pq_kem.unwrap(self._private.read_bytes(), self._sealed.read_bytes())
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
            "enrolled": self._private.exists() and self._sealed.exists(),
            "algorithm": meta.get("algorithm"),
            "sealed_bytes": meta.get("sealed_bytes", 0),
            "private_key_file": str(self._private) if self._private.exists() else None,
        }

    # -- helpers -------------------------------------------------------
    @staticmethod
    def _write(path: Path, data: bytes, secret: bool = False) -> None:
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_bytes(data)
        if secret:
            os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)
        os.replace(tmp, path)


def default_escrow_dir(vault_root: Optional[Path | str] = None) -> Path:
    """Escrow lives beside the vault unless an explicit root is given."""
    base = Path(vault_root) if vault_root else Path(os.environ.get("GENESIS_VAULT_DIR", "data/backups"))
    return Path(base) / "escrow"

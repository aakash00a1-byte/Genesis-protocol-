"""Hybrid post-quantum key wrapping (X25519 + ML-KEM-768).

Why hybrid: ML-KEM is the NIST-standardised lattice KEM (FIPS 203). It is
believed hard for classical *and* quantum attackers, but it is young, so it is
never used alone. The shared secret is the HKDF-SHA256 of *both* the X25519
ECDH result and the ML-KEM shared secret, so an attacker must break both.

Honesty rules for this module:

* If ``cryptography`` or its ML-KEM support is missing, every call raises
  :class:`PQUnavailableError`. There is no silent fall back to classical-only
  wrapping, because a caller that asked for post-quantum protection would then
  believe it had it.
* Nothing here claims the lattice problem is *proven* hard. It is the best
  analysed assumption we have (LWE), and it is standardised, which is a
  different and weaker statement.
* Sizes are read from the library, never hardcoded in a claim.
"""
from __future__ import annotations

import base64
import hashlib
import os
from dataclasses import dataclass
from typing import Tuple

MAGIC = b"GQK1"
INFO_KEM = b"genesis/pq-hybrid/v1"
INFO_WRAP = b"genesis/pq-wrap/v1"


class PQUnavailableError(RuntimeError):
    """Raised when post-quantum primitives are not available (fail closed)."""


def _backend():
    """Return (x25519, mlkem) modules, or raise PQUnavailableError."""
    try:
        from cryptography.hazmat.primitives.asymmetric import mlkem, x25519
        from cryptography.hazmat.primitives import serialization  # noqa: F401
    except Exception as exc:  # pragma: no cover - exercised via monkeypatch
        raise PQUnavailableError(
            "post-quantum wrapping unavailable: install cryptography with ML-KEM "
            "support (cryptography.hazmat.primitives.asymmetric.mlkem)"
        ) from exc
    if not hasattr(mlkem, "MLKEM768PrivateKey"):
        raise PQUnavailableError(
            "this cryptography build has no ML-KEM-768; upgrade the cryptography package"
        )
    return x25519, mlkem


def available() -> bool:
    """True when real ML-KEM-768 can be used here."""
    try:
        _backend()
        return True
    except PQUnavailableError:
        return False


@dataclass(frozen=True)
class HybridKeyPair:
    public: bytes
    private: bytes


def generate() -> HybridKeyPair:
    """A fresh hybrid keypair: X25519 (32B) || ML-KEM-768 public (1184B)."""
    x25519, mlkem = _backend()
    from cryptography.hazmat.primitives import serialization

    x_priv = x25519.X25519PrivateKey.generate()
    m_priv = mlkem.MLKEM768PrivateKey.generate()
    pub = (
        x_priv.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw
        )
        + m_priv.public_key().public_bytes_raw()
    )
    priv = (
        x_priv.private_bytes(
            serialization.Encoding.Raw,
            serialization.PrivateFormat.Raw,
            serialization.NoEncryption(),
        )
        + m_priv.private_bytes_raw()
    )
    return HybridKeyPair(public=pub, private=priv)


def _split_public(public: bytes):
    x25519, _ = _backend()
    from cryptography.hazmat.primitives import serialization

    if not isinstance(public, (bytes, bytearray)) or len(public) < 33:
        raise ValueError("hybrid public key is truncated")
    x_raw, m_raw = bytes(public[:32]), bytes(public[32:])
    x_pub = x25519.X25519PublicKey.from_public_bytes(x_raw)
    return x_pub, m_raw, serialization


def _split_private(private: bytes):
    x25519, mlkem = _backend()
    from cryptography.hazmat.primitives import serialization

    if not isinstance(private, (bytes, bytearray)) or len(private) < 33:
        raise ValueError("hybrid private key is truncated")
    x_priv = x25519.X25519PrivateKey.from_private_bytes(bytes(private[:32]))
    m_priv = mlkem.MLKEM768PrivateKey.from_seed_bytes(bytes(private[32:]))
    return x_priv, m_priv, serialization


def _combine(x_shared: bytes, m_shared: bytes, ciphertext: bytes) -> bytes:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    return HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=hashlib.sha256(ciphertext).digest(),
        info=INFO_KEM,
    ).derive(x_shared + m_shared)


def encapsulate(public: bytes) -> Tuple[bytes, bytes]:
    """Return (ciphertext, shared_secret). ciphertext = eph X25519 pub || ML-KEM ct."""
    x_pub, m_raw, serialization = _split_public(public)
    x25519, mlkem = _backend()
    eph = x25519.X25519PrivateKey.generate()
    x_shared = eph.exchange(x_pub)
    m_shared, m_ct = mlkem.MLKEM768PublicKey.from_public_bytes(m_raw).encapsulate()
    eph_pub = eph.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    )
    ct = eph_pub + m_ct
    return ct, _combine(x_shared, m_shared, ct)


def decapsulate(private: bytes, ciphertext: bytes) -> bytes:
    """Recover the shared secret. Raises ValueError on a tampered ciphertext."""
    x25519, mlkem = _backend()
    from cryptography.hazmat.primitives import serialization

    if len(ciphertext) < 33:
        raise ValueError("hybrid ciphertext is truncated")
    eph_raw, m_ct = bytes(ciphertext[:32]), bytes(ciphertext[32:])
    x_priv, m_priv, _ = _split_private(private)
    x_pub = x25519.X25519PublicKey.from_public_bytes(eph_raw)
    x_shared = x_priv.exchange(x_pub)
    m_shared = m_priv.decapsulate(m_ct)
    return _combine(x_shared, m_shared, bytes(ciphertext))


def _fernet_key(secret: bytes) -> bytes:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    raw = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=INFO_WRAP).derive(secret)
    return base64.urlsafe_b64encode(raw)


def wrap(public: bytes, plaintext: bytes) -> bytes:
    """Seal bytes to a hybrid public key. Format: MAGIC || ct_len(2) || ct || Fernet."""
    from cryptography.fernet import Fernet

    ct, secret = encapsulate(public)
    if len(ct) > 0xFFFF:
        raise ValueError("hybrid ciphertext too large to frame")
    token = Fernet(_fernet_key(secret)).encrypt(plaintext)
    return MAGIC + len(ct).to_bytes(2, "big") + ct + token


def unwrap(private: bytes, blob: bytes) -> bytes:
    """Open a blob produced by :func:`wrap`. Raises on tamper or a wrong key."""
    from cryptography.fernet import Fernet, InvalidToken

    if not blob or not blob.startswith(MAGIC):
        raise ValueError("not a hybrid-wrapped blob")
    if len(blob) < 6:
        raise ValueError("hybrid-wrapped blob is truncated")
    ct_len = int.from_bytes(blob[4:6], "big")
    ct = blob[6:6 + ct_len]
    token = blob[6 + ct_len:]
    if len(ct) != ct_len or not token:
        raise ValueError("hybrid-wrapped blob is truncated")
    try:
        secret = decapsulate(private, ct)
        return Fernet(_fernet_key(secret)).decrypt(token)
    except InvalidToken as exc:
        raise ValueError("wrong key or tampered blob") from exc


def describe() -> dict:
    """Sizes and names read from the library, for honest reporting."""
    if not available():
        return {"available": False, "algorithm": None, "public_bytes": 0,
                "private_bytes": 0, "ciphertext_bytes": 0}
    key = generate()
    ct, _ = encapsulate(key.public)
    return {
        "available": True,
        "algorithm": "X25519 + ML-KEM-768 (FIPS 203), HKDF-SHA256",
        "public_bytes": len(key.public),
        "private_bytes": len(key.private),
        "ciphertext_bytes": len(ct),
    }


def _main(argv=None) -> int:
    """Key generation for the backup-key escrow.

    The private key is printed once and never written to disk by this tool: the
    operator stores it off the machine (password manager, paper, another host).
    A private key file sitting next to the vault would make the escrow useless.
    """
    import argparse
    import json
    import sys

    parser = argparse.ArgumentParser(prog="python3 -m genesis_protocol.security.pq_kem")
    sub = parser.add_subparsers(dest="cmd", required=True)
    gen = sub.add_parser("gen-key", help="print a fresh hybrid keypair (base64)")
    gen.add_argument("--json", action="store_true", help="print both keys as JSON")
    sub.add_parser("describe", help="report the backend and its sizes")
    args = parser.parse_args(argv)

    if args.cmd == "describe":
        print(describe())
        return 0
    pair = generate()
    private_b64 = base64.b64encode(pair.private).decode()
    public_b64 = base64.b64encode(pair.public).decode()
    if args.json:
        print(json.dumps({"private_b64": private_b64, "public_b64": public_b64}))
    else:
        print("# keep PRIVATE somewhere off this machine; paste PUBLIC into enrol()")
        print(f"PRIVATE_B64={private_b64}")
        print(f"PUBLIC_B64={public_b64}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    import sys

    sys.exit(_main())

"""Post-quantum key wrapping and backup-key escrow.

The module claims to use real ML-KEM-768, so these tests check the real
primitive: a round trip, a wrong key, a tampered ciphertext, and the escrow's
one job - recovering the backup key after it is lost.

Honesty is part of the contract: with no ML-KEM backend the escrow must refuse
rather than quietly fall back to classical-only wrapping, and the plaintext
backup key must never appear in the escrow directory.
"""
import json

import pytest

from genesis_protocol.recovery.escrow import EscrowError, KeyEscrow
from genesis_protocol.security import pq_kem
from genesis_protocol.security.encryption import EncryptionService
from genesis_protocol.security.pq_kem import PQUnavailableError

needs_pq = pytest.mark.skipif(
    not pq_kem.available(), reason="cryptography without ML-KEM support"
)


def test_availability_is_reported_truthfully():
    assert isinstance(pq_kem.available(), bool)


@needs_pq
def test_describe_reports_sizes_from_the_library():
    info = pq_kem.describe()
    assert info["available"] is True
    assert "ML-KEM-768" in info["algorithm"] and "X25519" in info["algorithm"]
    # FIPS 203 ML-KEM-768: 1184-byte public key, 1088-byte ciphertext.
    assert info["public_bytes"] == 32 + 1184
    assert info["ciphertext_bytes"] == 32 + 1088


@needs_pq
def test_wrap_round_trip():
    pair = pq_kem.generate()
    blob = pq_kem.wrap(pair.public, b"the backup key")
    assert blob.startswith(pq_kem.MAGIC)
    assert pq_kem.unwrap(pair.private, blob) == b"the backup key"


@needs_pq
def test_a_different_key_cannot_open_the_blob():
    blob = pq_kem.wrap(pq_kem.generate().public, b"secret")
    with pytest.raises(ValueError):
        pq_kem.unwrap(pq_kem.generate().private, blob)


@needs_pq
def test_tampered_and_truncated_blobs_are_refused():
    pair = pq_kem.generate()
    blob = bytearray(pq_kem.wrap(pair.public, b"secret"))

    flipped = bytearray(blob)
    flipped[40] ^= 0x01
    with pytest.raises(ValueError):
        pq_kem.unwrap(pair.private, bytes(flipped))

    with pytest.raises(ValueError):
        pq_kem.unwrap(pair.private, bytes(blob[:100]))
    with pytest.raises(ValueError):
        pq_kem.unwrap(pair.private, b"NOPE" + bytes(blob[4:]))


@needs_pq
def test_escrow_recovers_a_lost_backup_key(tmp_path):
    key = "genesis-backup-key-for-test"
    sealed = EncryptionService(key=key).encrypt("a backup nobody should lose")
    pair = pq_kem.generate()
    escrow = KeyEscrow(tmp_path / "escrow")
    escrow.enrol(key, pair.public)

    recovered = escrow.recover(pair.private)
    assert recovered == key
    assert EncryptionService(key=recovered).decrypt(sealed) == "a backup nobody should lose"


@needs_pq
def test_neither_the_backup_key_nor_the_private_key_is_written(tmp_path):
    """The private key must not sit beside the vault, or the escrow is decoration."""
    key = "plaintext-key-marker-9f3a"
    pair = pq_kem.generate()
    escrow = KeyEscrow(tmp_path)
    escrow.enrol(key, pair.public)

    for path in tmp_path.iterdir():
        data = path.read_bytes()
        assert key.encode() not in data, f"{path.name} leaks the backup key"
        assert pair.private not in data, f"{path.name} stores the private key"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["backup-key.pqkem", "escrow.json"]
    meta = json.loads((tmp_path / "escrow.json").read_text())
    assert key not in json.dumps(meta)
    assert "off this machine" in meta["note"]


@needs_pq
def test_escrow_refuses_to_overwrite_without_rotation(tmp_path):
    pair = pq_kem.generate()
    escrow = KeyEscrow(tmp_path)
    escrow.enrol("first", pair.public)
    with pytest.raises(EscrowError):
        escrow.enrol("second", pair.public)
    escrow.enrol("second", pair.public, rotate=True)
    assert escrow.recover(pair.private) == "second"


@needs_pq
def test_a_tampered_escrow_is_refused(tmp_path):
    pair = pq_kem.generate()
    escrow = KeyEscrow(tmp_path)
    escrow.enrol("key", pair.public)
    sealed = tmp_path / "backup-key.pqkem"
    data = bytearray(sealed.read_bytes())
    data[60] ^= 0x01
    sealed.write_bytes(bytes(data))
    with pytest.raises(EscrowError):
        escrow.recover(pair.private)


def test_escrow_fails_closed_without_mlkem(tmp_path, monkeypatch):
    monkeypatch.setattr(pq_kem, "available", lambda: False)
    escrow = KeyEscrow(tmp_path)
    assert escrow.status()["available"] is False
    with pytest.raises(PQUnavailableError):
        escrow.enrol("key", b"\x00" * 1216)
    assert not (tmp_path / "backup-key.pqkem").exists()


def test_missing_backend_is_reported_not_silently_classical(monkeypatch):
    def boom():
        raise PQUnavailableError("no mlkem")

    monkeypatch.setattr(pq_kem, "_backend", boom)
    assert pq_kem.available() is False
    assert pq_kem.describe()["available"] is False
    with pytest.raises(PQUnavailableError):
        pq_kem.generate()


@needs_pq
def test_the_key_generation_cli_prints_a_usable_pair():
    """The owner must be able to make a keypair without a private key file."""
    import base64
    import json
    import subprocess
    import sys

    out = subprocess.run(
        [sys.executable, "-m", "genesis_protocol.security.pq_kem", "gen-key", "--json"],
        capture_output=True, text=True, check=True,
    ).stdout
    pair = json.loads(out)
    private = base64.b64decode(pair["private_b64"])
    public = base64.b64decode(pair["public_b64"])
    assert len(private) == 96 and len(public) == 1216
    assert pq_kem.unwrap(private, pq_kem.wrap(public, b"ok")) == b"ok"

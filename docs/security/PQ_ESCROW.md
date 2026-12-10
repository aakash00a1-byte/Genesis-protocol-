# Post-quantum escrow for the backup key

## The hole this closes

`BackupVault` fails closed: no `GENESIS_BACKUP_KEY`, no backup. That is correct,
but it leaves one operational failure mode — lose the key and every backup is
unreadable even though the files are intact. The escrow closes that hole
**without touching the backup container format**, so nothing already on disk
changes and nothing needs migrating.

## What it actually is

The owner generates a hybrid keypair **once**, on any machine:

```bash
python3 -m genesis_protocol.security.pq_kem gen-key
# PRIVATE_B64=...   -> store this OFF the machine (password manager, paper, other host)
# PUBLIC_B64=...    -> this is safe to paste into enrol()
```

Then the vault directory holds only:

| File | Contents |
|---|---|
| `backup-key.pqkem` | the backup key, sealed to the public half |
| `escrow.json` | algorithm + sizes + a note; **no key material** |

**The private key is never written by this project.** That is deliberate: if the
sealed key and the key that opens it sat in the same directory, an attacker who
copied that directory would get both and the escrow would be decoration. A test
asserts the directory contains exactly those two files and that neither contains
the backup key or the private key.

## Why hybrid, and what it does not claim

ML-KEM support landed in `cryptography` 47.0.0 (verified by bisecting 45/46/47/48
on 2026-11-24); with an older build the escrow is simply unavailable.

`genesis_protocol/security/pq_kem.py` combines **X25519 ECDH** and
**ML-KEM-768** (FIPS 203, the lattice KEM) with HKDF-SHA256 over both shared
secrets. An attacker has to break *both* assumptions, so a young lattice
parameter set cannot be the single point of failure, and a quantum computer
cannot be the single point of failure either.

Honest limits, stated on purpose:

- **Standardised is not proven.** No one has proven LWE is hard. "No known
  classical or quantum algorithm breaks it efficiently" is the accurate claim.
- **Your private key is the escrow.** Lose it and the escrow is gone, like a
  paper key. It is not stored in an HSM and is not split across shares.
- **Implementation risk is real.** Side channels, a bad RNG, or a bad
  parameter set break systems whose math is fine. That is why the primitives
  come from the audited `cryptography` library rather than hand-written code.
- **This is not the backup encryption.** Backups still use Fernet. The escrow
  only protects the *key* to those backups.

## Usage

```python
import base64, os
from genesis_protocol.recovery.escrow import KeyEscrow, default_escrow_dir

escrow = KeyEscrow(default_escrow_dir())
escrow.enrol(os.environ["GENESIS_BACKUP_KEY"], base64.b64decode(PUBLIC_B64))

# ... months later, the backup key is lost:
key = escrow.recover(base64.b64decode(PRIVATE_B64))
```

Owner-only over HTTP:

- `GET /api/recovery/escrow` — state (never the key)
- `POST /api/recovery/escrow` — enrol the key already in `GENESIS_BACKUP_KEY`
  with `{"public_b64": "..."}` (`"rotate": true` replaces an existing escrow).
  Only the *public* key travels in the request; the backup key is read from the
  environment, so it cannot land in a request log. Recovery is a local CLI step
  on purpose — the private key is never sent to the server.
- `GET /api/pq/status` — public capability report: whether this deployment has
  ML-KEM, and the library's real key/ciphertext sizes.

## Fail closed

No ML-KEM backend → `enrol()` raises `PQUnavailableError` and writes nothing.
There is deliberately **no silent fall back to classical-only wrapping**: a
caller that asked for post-quantum protection must not be told it has it when
it does not.

## Rotation

`enrol(key, public, rotate=True)` reseals to whatever public key you pass. If you
generate a **new** keypair, the old escrow becomes unreadable, so re-escrow
immediately and keep the old private key until you are sure the old backups are
gone.

## Tests

`tests/test_pq_kem.py` — round trip, wrong key, tampered and truncated blobs,
escrow recovery after key loss, "neither the backup key nor the private key is
written", rotation, tampered escrow, and the fail-closed paths (11 tests, real
ML-KEM, no mocks of the primitive).

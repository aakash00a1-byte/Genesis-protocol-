# Continuity: what to do when the person who built this is not there

This page exists so that Genesis does not depend on one person being reachable.
It is written for a stranger who has the repository, the Space and about an hour.

Read this first, in this order:

```bash
curl -s https://genesisno-genesis-automaton.hf.space/api/bits | python3 -m json.tool
curl -s https://genesisno-genesis-automaton.hf.space/api/version
curl -s https://genesisno-genesis-automaton.hf.space/api/identity | python3 -m json.tool
```

`/api/bits` is the honest answer to "what works right now": each bit is 1 only
if the thing it describes is true, and every 0 carries the fix that would turn it
on. `/api/health` only says the process is alive — that is a weaker claim.

## Where the pieces live

| Piece | Where |
|---|---|
| Code | `github.com/aakash00a1-byte/Genesis-protocol-` |
| Running service | Hugging Face Space `genesisno-genesis-automaton` |
| Runtime secrets | Space → Settings → Variables and secrets |
| CI secrets | GitHub → Settings → Secrets and variables → Actions |
| Owner gate | `GLUTEN_OWNER_IDS` (comma separated), read by `genesis_protocol/agentic/policy.py` |
| Command admins (Telegram + web) | `TELEGRAM_ADMIN_IDS` / `TELEGRAM_ADMIN_ID` — a **different list** from the owner gate |
| Signing key for agent commits | `SSH_SIGNING_KEY` (Actions secret) |

Secrets in use: `HF_TOKEN`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_WEBHOOK_SECRET`,
`TELEGRAM_ADMIN_ID`, `OPENHANDS_API_KEY`, `SSH_SIGNING_KEY`,
`SSH_SIGNING_KEY_FINGERPRINT`, `AGENT_GH_TOKEN`, `GITHUB_TOKEN`, plus one key per
AI provider. Rotation procedure: [API_KEY_ROTATION.md](API_KEY_ROTATION.md).
Backup and restore: [BACKUP_AND_RECOVERY.md](BACKUP_AND_RECOVERY.md).

## What breaks first, in order

1. **A vendor retires a model.** The configured model starts returning 404/410,
   which reads exactly like a bad key. Check with:

   ```bash
   python3 scripts/verify_model_catalog.py --strict
   ```

   It compares the catalog against Google's own endpoint and OpenRouter's public
   list. `WRONG` means a number is off; `RETIRED` means the vendor no longer
   lists that id. Fix by updating `MODEL_CATALOG` in
   `genesis_protocol/ai/scoring_engine.py`.

2. **A key expires or is revoked.** `/api/bits` shows the provider count dropping
   and names the providers that are down. Rotate the key in the Space, redeploy.

3. **The Space stops building.** The last good commit is on `main`; re-run
   "Deploy to Hugging Face Space" from the Actions tab, or rebuild from the
   Space UI. `BUILD_DATE` in the image tells you which day it last built.

4. **The catalog drifts silently.** Nothing breaks, but routing starts choosing
   on wrong numbers. The script above is the only check; run it monthly.

## Break-glass: when nobody can approve

The owner gate is deliberate. `/approve` merges and deploys, so it must stay a
human decision — but it must not be *one* human. Two independent ways out:

1. **Second owner id.** `GLUTEN_OWNER_IDS=111222333,444555666`. Set it in the
   Space before it is needed. Note what the bit means: it counts ids, not people.
   Two ids on one person's two devices is still one person.

   The ids must be **Telegram user ids**: nine or ten digits, obtainable from
   `@userinfobot`. A value like `1,51` is a web database row id or a test
   leftover — it matches no sender, so the gate reads as configured while nobody
   is actually the owner. `/api/bits` reports those ids as unusable instead of
   counting them.
2. **Direct merge.** Anyone with repository write access can merge a pull request
   that has green CI and evidence bound to the head commit. That is the same
   gate, reached by a different door; it does not weaken anything.

Do not add auto-approval to "solve" an absent owner. An autonomous agent that
merges its own work unsupervised is the failure this gate exists to prevent.

## First hour for a new maintainer

1. Read `/api/bits`. Write down which bits are 0.
2. Read the last 20 commits: `git log --oneline -20`.
3. Run the suite: `.venv/bin/python -m pytest -q` (about two minutes).
4. Run `python3 scripts/verify_model_catalog.py`.
5. Take one bit from 0 to 1 and open a pull request. That is the whole job.

## What is not here

Genesis is not a trained model. The reasoning comes from third-party APIs; this
repository is the harness around them — routing, tools, memory, verification,
and the Telegram and web interfaces. Do not look for weights to retrain.

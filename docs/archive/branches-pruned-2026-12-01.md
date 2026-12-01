# Branches pruned 2026-12-01

Historical record only. `origin` now carries `main` and nothing else. Every
branch below was deleted after checking, not assuming: a merged PR, no
patch-unique commit against `main`, or content already on `main` via a squash
merge. The tips are recorded so any ref can be restored.

## 1. PR branches deleted after merge (10)

| branch | tip | PR |
|---|---|---|
| `ci/mobile-apk-manual` | `b4e3d9c097f2ad7a8c9da76f661f3ae92ba6cb84` | #107 |
| `docs/branch-prune-record` | `77be94f3de48a249e4bfc5012b717d8493fcd086` | #108 |
| `docs/v8-surfaces` | `9914121b69d30692607713971ac893804250c9a3` | #102 |
| `feat/ai-sangh-surface` | `b2db7e96ff9554de0958e3fe545b2c4b311f6036` | #100 |
| `feat/production-verification-v8` | `97376ef62561c84ab141b55220e2124c7a58cd89` | #101 |
| `fix/gate-failure-diagnostics` | `55a48018651165b3653940ce03c7e050c939edef` | #104 |
| `fix/host-hf-only` | `07f48e4c98228b16abf7d63db2649cc49e4e4b09` | #106 |
| `fix/research-report-determinism` | `ce680d73c3f858c1696da3ea0daa4370fbf034bc` | #99 |
| `fix/telegram-admin-env-tests` | `a06a9171722063db08de9d7209c3a4b037bfaf34` | #105 |
| `fix/verify-production-sse-logs` | `3a3c59641a498e6cd99cbfa872989fc4117e2d79` | #103 |

## 2. Dead remote refs (18)

Superseded features (verified present on `main`), abandoned experiments,
or pre-V7 branches months out of date. `gh-pages` was safe to drop because
GitHub Pages is not enabled for this repo (`GET /repos/.../pages` -> 404).

| branch | tip |
|---|---|
| `agent/self-improve-add-a-missing-regression-test-for-a-rece` | `e047245b1a7fbe1820110d183b244286682e2a45` |
| `agent/self-improve-owner-order-genesis-v6-evolution-ko-aage` | `646924fc89a7ac42dc31aa7b2a185bd3f4c10040` |
| `feat/gluten-runtime-commands-github` | `5ac5cf1746687828caa06edc1a26c6503c3c52de` |
| `feature/genesis-powers` | `f5d839a115636794e464c17067b84abfc96c019e` |
| `fix/large-conversations` | `4dc0e5f94ae88396f80584bcbe1999ff5e5595fb` |
| `fix/none-response-handling` | `778260918db96a0d86c0c74a9f010730e30ebea2` |
| `fix/register-webhook-secret-token` | `e647acb1ed90f536dc9f13fb13ed77ad641b8520` |
| `genesis-v5-recovered` | `6e20555c991cb8be3c9c514ca79d71fbf3f0b94d` |
| `genesis-v5-upgrade` | `81f81ada74e4454331f3e84df53ab750a479b7f3` |
| `gh-pages` | `0571d84a1930b4bd17da5ab16fb46e76782e23a8` |
| `railway/fix-deploy-2c602d` | `e6f4033c14ae5dbfa78111712f6611bb70b4f274` |
| `revert-1-railway/fix-deploy-2c602d` | `9c0de5e374a6f3e3000df49a015874687f3c0241` |
| `security/phase2-queue-atomicity` | `3512232c529c8342e05b9caea64d7a0b2516a533` |
| `security/rate-limit-fallback` | `14d0f1d8f4c16c41aecd06e8864b44d800fea1f2` |
| `test-api-write` | `3ee023d9ac468a848e548befe4e23fac419837be` |
| `test-token` | `810ab25443f955c2a1f10197b8378ce3e3096145` |
| `test/webhook-secret-endpoint` | `8f8942a4c587d618a1f5f6c14902eafe60d9a879` |
| `web` | `f063afa3cc48106162232182b64cdeac0abcfc5e` |

## 3. Sandbox-local branches (12)

Never pushed. Each was either fully applied to `main` (`patch-unique=0`) or
an older snapshot of work that `main` already contains in newer form.

| branch | tip |
|---|---|
| `feat/ai-sangh` | `65bbae363e2a900fb10c9707994f84b260adc912` |
| `feat/constitution-and-research-foundation` | `6673fa30bb2d627e5c881ac022b262718f4d0bb8` |
| `feat/instagram-publisher` | `a007bedebb69efd66e71215539f64dae73a5e0de` |
| `feat/research-engine` | `df078dffd7ea9c85ecd316add2f3db4c54c4bc60` |
| `feat/signed-commit-architecture` | `550fa7664bcae58f5718e28fdfedd9ba8b1200f8` |
| `feat/signed-commit-verification` | `4f0c8d5aa5e38ddb0cd22c4afa752d0a6d24c7a1` |
| `fix/provider-context-and-failures` | `55d0cecd2a7950d9dd0d25688f2d5ced016a7933` |
| `fix/startup-provider-check` | `31256e5b00c8ca49d590af586c028654dbade12e` |
| `pr105` | `a06a9171722063db08de9d7209c3a4b037bfaf34` |
| `sec/harden-diagnostics-and-code-execution` | `67ad89ee2fd086ff5198d0a326c35c4a59415e4b` |
| `security/v7-recovery` | `b23fb372a664f0228c4a9f94727496ef1c4987a5` |
| `sim-a` | `d12714d550e23409c73d794681462444cd2a9555` |

## Restore

```bash
# remote ref
git push origin <tip-sha>:refs/heads/<branch>

# local ref
git branch <branch> <tip-sha>
```

# Branches pruned 2026-12-01

Historical record only. These refs were removed after their work landed on
`main` (squash merges leave the old branch behind) or after they were
abandoned. The tips are recorded so a ref can be restored if ever needed.

## Remote branches

| branch | tip |
|---|---|
| `agent/self-improve-add-a-missing-regression-test-for-a-rece` | `521eb2b411d2a1ebbac20f4c847229634636dd59` |
| `agent/self-improve-owner-order-genesis-v6-evolution-ko-aage` | `646924fc89a7ac42dc31aa7b2a185bd3f4c10040` |
| `feat/gluten-runtime-commands-github` | `5ac5cf1746687828caa06edc1a26c6503c3c52de` |
| `feature/genesis-powers` | `f5d839a115636794e464c17067b84abfc96c019e` |
| `fix/large-conversations` | `4dc0e5f94ae88396f80584bcbe1999ff5e5595fb` |
| `fix/none-response-handling` | `778260918db96a0d86c0c74a9f010730e30ebea2` |
| `fix/register-webhook-secret-token` | `e647acb1ed90f536dc9f13fb13ed77ad641b8520` |
| `genesis-v5-recovered` | `6e20555c991cb8be3c9c514ca79d71fbf3f0b94d` |
| `genesis-v5-upgrade` | `81f81ada74e4454331f3e84df53ab750a479b7f3` |
| `gh-pages` | `0571d84a1930b4bd17da5ab16fb46e76782e23a8` |
| `railway/fix-deploy-2c602d` | `fd4a694e2152f8375996a0e3c9de51c27fcfa049` |
| `revert-1-railway/fix-deploy-2c602d` | `4be5343b21e374eae5971cc93c6be2a0d61af1b6` |
| `security/phase2-queue-atomicity` | `3512232c529c8342e05b9caea64d7a0b2516a533` |
| `security/rate-limit-fallback` | `14d0f1d8f4c16c41aecd06e8864b44d800fea1f2` |
| `test-api-write` | `3ee023d9ac468a848e548befe4e23fac419837be` |
| `test-token` | `810ab25443f955c2a1f10197b8378ce3e3096145` |
| `test/webhook-secret-endpoint` | `8f8942a4c587d618a1f5f6c14902eafe60d9a879` |
| `web` | `f063afa3cc48106162232182b64cdeac0abcfc5e` |

## Local-only branches (sandbox remnants)

| branch | tip |
|---|---|
| `docs/v8-surfaces` | `9914121b69d30692607713971ac893804250c9a3` |
| `feat/ai-sangh` | `21621cedaf4ec1660ccfcb642de2e910485fbc96` |
| `feat/ai-sangh-surface` | `ae89249a484884046ca359e4cbd3a536dbc55724` |
| `feat/constitution-and-research-foundation` | `6673fa30bb2d627e5c881ac022b262718f4d0bb8` |
| `feat/instagram-publisher` | `92252accd78c6b31d77cacb7114a1365705db9a2` |
| `feat/production-verification-v8` | `97376ef62561c84ab141b55220e2124c7a58cd89` |
| `feat/research-engine` | `3d33304b8f7f7f39052a96527f5fcd52f73bc1e6` |
| `feat/signed-commit-architecture` | `088d21c5761ba89344f79846bf11794d750d8936` |
| `feat/signed-commit-verification` | `4f0c8d5aa5e38ddb0cd22c4afa752d0a6d24c7a1` |
| `fix/host-hf-only` | `07f48e4c98228b16abf7d63db2649cc49e4e4b09` |
| `fix/provider-context-and-failures` | `55d0cecd2a7950d9dd0d25688f2d5ced016a7933` |
| `fix/research-report-determinism` | `3091e4ed84ed48435b4fc3c28ab2de243669f671` |
| `fix/startup-provider-check` | `431d82cca83be8377a2eeb7a88c37bd4f46d3533` |
| `pr105` | `a06a9171722063db08de9d7209c3a4b037bfaf34` |
| `sec/harden-diagnostics-and-code-execution` | `67ad89ee2fd086ff5198d0a326c35c4a59415e4b` |
| `security/v7-recovery` | `b23fb372a664f0228c4a9f94727496ef1c4987a5` |
| `sim-a` | `d12714d550e23409c73d794681462444cd2a9555` |

## Restore

```bash
# remote: recreate the ref at the recorded tip
git push origin <tip-sha>:refs/heads/<branch>

# local
git branch <branch> <tip-sha>
```

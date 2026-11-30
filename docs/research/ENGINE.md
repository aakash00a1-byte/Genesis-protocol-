# The research engine: what runs, what it refuses, and what it is not

This document describes the engine as it exists in code, not as it is hoped to
be. Every claim below is backed by a test in `tests/test_research_engine.py` or
`tests/test_research_benchmarks.py`.

## The pipeline

```
question -> literature -> hypothesis -> model -> experiment
         -> measurement -> verification -> report
```

`genesis_protocol/research/cycle.py` owns the gates: a stage cannot be skipped, a
stage cannot advance without its evidence, and `report` cannot be reached without
a **passing, independent** verification. `genesis_protocol/research/engine.py`
owns the content that flows through those gates.

| Module | What it does | What it refuses |
|---|---|---|
| `sources.py` | collects sources with origin, citation and content hash | a source with no citation; counting two copies of one upstream as two sources |
| `claims.py` | keeps facts, assumptions, hypotheses and unknowns apart | a "fact" with no known source; a hypothesis with no falsifiable test; an assumption that does not say what would break it |
| `models.py` | a formalism plus its assumptions plus a prediction | a model with no stated assumptions |
| `fitting.py` | closed-form fits (log-log least squares, two-point ratio, log-linear decay) with r-squared and residuals | fits the data cannot support |
| `simulation.py` | RK4 integration and zero-crossing timing for the nonlinear pendulum | an amplitude of zero, a non-positive step |
| `verification.py` | independent check of a produced value | a producer verifying its own output; two "methods" that are the same method |
| `engine.py` | runs a `Study` through the cycle, writes the report | a report without a passing check; deleting a refuted hypothesis |
| `benchmarks.py` | five published-result reproductions and one negative control | claiming a physical experiment |

## What actually runs

`python3 -m genesis_protocol.research.benchmarks` executes six studies offline:

| Study | Kind | Expected | Observed (this machine) | Verdict |
|---|---|---|---|---|
| `kepler_third_law` | published table (NASA) | exponent 1.5 +/- 0.03 | 1.4982 (r2 = 0.9999995) | supported |
| `pendulum_small_angle` | numerical experiment | 2.00641 s +/- 1 ms | 2.00646 s | supported |
| `pendulum_amplitude_independence` | numerical experiment, **negative control** | ratio 1.000 +/- 0.005 | 1.0159 | **refuted** |
| `radioactive_decay` | published constant (I-131) | 8.0252 d +/- 0.1 | 8.0252 d | supported |
| `free_fall_g` | published constant (NIST g) | 9.80665 m/s^2 +/- 1e-3 | 9.80665 m/s^2 | supported |
| `ideal_gas_constant` | published constant (R) | 8.31446 +/- 0.01 | 8.31446 | supported |

The negative control is the point. `T = 2*pi*sqrt(L/g)` is a *small-angle*
approximation; at 0.5 rad the true period is about 1.6 % longer, and the engine
refutes the independence claim, records the refutation permanently in the
hypothesis book and the ledger, and writes **no report**. A pipeline that cannot
do that cannot support a true hypothesis either.

## Provenance and reproducibility

Every report carries:

- each source's citation, origin and content SHA-256;
- the model's `spec_hash` over formalism, assumptions and parameters;
- the measurement method and every observation;
- the verification detail (`|actual - expected|` against the tolerance);
- the exact reproduction command and the Python/platform fingerprint;
- the whole report's own SHA-256 (`ResearchResult.report_hash`).

The ledger is append-only and hash-chained (`ledger.verify()` returns the first
broken index). Two runs of the same study produce the same `report_hash` **on the
same machine** — the report carries the Python/platform fingerprint, so a
different environment legitimately produces a different hash. Same environment,
same hash; that is what the test asserts.

## What may and may not be claimed

`ResearchResult.claim_allowed` is not "the agent found something". It is computed
from four things:

1. the cycle completed and its verification passed with a checker that is not the
   producer (`cycle.can_claim_discovery()`);
2. the data lineage is **published or measured**, and a published lineage names
   its source (`Study.provenance`, `Provenance.supports_world_claim()`);
3. the lineage is **not circular**: the value under test is not in the generator's
   declared inputs (`Provenance.is_circular()`);
4. the value was **independently recomputed** (`Study.recompute`, run by the
   verifier itself), not merely asserted by the producer.

A different verifier *name* is not independence. `IndependentVerifier.verify()`
requires a `recompute` callable, runs it over the evidence, and refuses if the
producer's reported value disagrees with what the recomputation returns. It also
refuses a check that runs the producer's own method. With no recomputation the
result is `independent=False`, which means: no verification stage, no report,
`status="unverified"`, and no claim.

### Independence and provenance are derived, not asserted

Two things a caller used to be able to declare are now computed:

* `VerificationResult.passed` and `.independent` are **properties**, not fields.
  Independence is true only when the checker differs from the producer, the check
  method differs from the producer's method, and `recomputed` is set. There is no
  `independent=True` to pass, so a hand-built result with the flag set cannot
  exist.
* `ResearchCycle` accepts the verification stage only as a `VerificationResult`,
  and it **re-executes** the recomputation itself (`result.rerun()`). A dict of
  booleans is refused, and so is a result whose recomputation does not reproduce.
  The typed result is kept privately; a claim reads that, not the editable
  `records` dict.
* `Study.provenance` is a `Provenance(kind, source_id, generator, derived_from)`.
  Circularity is `study.quantity_name in provenance.derived_from` - the legacy
  `data_derived_from_expected` boolean is still accepted for old studies but it no
  longer decides anything, and a study with no declared lineage is `undeclared`,
  which cannot support a claim.

| study | method | independent method | outcome |
|---|---|---|---|
| `kepler_third_law` | log-log least squares on the published table | widest-pair ratio | `supported`, claimable |
| `pendulum_small_angle` | RK4 integration | analytic elliptic-integral series | `supported`, claimable |
| `radioactive_decay` | log-linear fit on a generated series | endpoint half-life | `supported`, **not** claimable (lineage `simulated`, derived from `half-life`) |
| `free_fall_g` | power-law fit on a generated series | single-endpoint g | `supported`, **not** claimable (lineage `simulated`, derived from `g`) |
| `ideal_gas_constant` | one arithmetic identity | none exists | `unverified`, no report, no claim |
| `pendulum_amplitude_independence` | RK4 at 0.5 rad | — | `refuted` (negative control) |

A study that generates its series from the published constant exercises the
fitting path and says nothing about the world; it keeps its report as a record of
*method* reproduction, with `claim_allowed=False`. A study with no second method
at all gets no report, because a report is quotable evidence for something
nothing checked.

`ResearchResult.publication_requires_owner` is always `True`: publishing a
discovery is `publish_discovery`, which `genesis_protocol/constitution.py`
reserves to the owner and `agentic/policy.py` denies to the agent outright.

## What this is not

- **Not a literature search.** Sources come from a small offline library of
  published constants and tables. A live collector plugs into `SourceSet`, but
  nothing here fetches a paper and pretends to have read it.
- **Not a discovery engine.** It reproduces published results and tests stated
  hypotheses. It does not invent new physics, and it does not claim to.
- **Not a laboratory.** The pendulum studies integrate an equation of motion;
  the others reproduce published numbers. No physical experiment is performed or
  implied.
- **Not self-verifying.** The engine refuses `checker == produced_by`, refuses a
  check that re-runs the producer's own method, and requires an actual
  recomputation. It is still not a proof against a hostile author: the
  recomputation is caller-supplied code in the caller's process. What it closes
  is the cheap forgery - a renamed producer, the same method twice, or a bare
  `{"passed": true}` - and it records the method and inputs so a human can check
  the claim.

## Long-term research directions

Questions about time, space, matter, molecules and "reality" are recorded as
directions that need measurable tests, not as findings. The engine's role there
is to make a claim falsifiable before anything is claimed - see
`docs/RESEARCH_MISSION.md` for the mission and the non-claims.

## Running it

```bash
python3 -m genesis_protocol.research.benchmarks                 # all six studies
python3 -m genesis_protocol.research.benchmarks --study kepler_third_law
python3 -m pytest tests/test_research_engine.py tests/test_research_benchmarks.py -q
```

State is written under `data/research/` (gitignored): `ledger.jsonl` and
`reports/*.md`.

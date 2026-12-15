---
name: benchmark-engineering
description: >
  Build fair, reproducible benchmarks for Genesis agents, models, tools,
  workflows, and scientific or coding capabilities.
triggers:
  - benchmark
  - agent evaluation
  - model comparison
  - performance evaluation
---

# Benchmark Engineering

## Workflow
1. Define the capability, target users, task distribution, and success criteria.
2. Build representative tasks, hidden holdouts, edge cases, and adversarial examples.
3. Establish a baseline and freeze dataset versions, prompts, tool permissions, and model settings.
4. Measure task success, correctness, latency, cost, resource use, safety violations, and calibration.
5. Repeat runs where stochasticity matters; report variance and confidence intervals.
6. Separate capability scores from safety and policy compliance.
7. Publish reproducible harnesses, raw results, exclusions, and known limitations.
8. Re-run after model, prompt, tool, or dependency changes.

## Guardrails
Do not cherry-pick runs or compare systems under unequal permissions and budgets.

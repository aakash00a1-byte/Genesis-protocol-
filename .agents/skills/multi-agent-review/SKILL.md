---
name: multi-agent-review
description: >
  Coordinate independent agents for adversarial review, evidence comparison,
  disagreement resolution, and human-verifiable consensus.
triggers:
  - multi agent review
  - agent debate
  - consensus
  - independent verification
---

# Multi-Agent Independent Review

## Workflow
1. Break the task into explicit claims or decisions with acceptance criteria.
2. Give reviewers independent context and distinct review roles to reduce correlated blind spots.
3. Require each reviewer to produce evidence, assumptions, confidence, and counterarguments.
4. Compare findings; do not treat majority vote as truth.
5. Route material disagreement to a fresh investigation with new evidence.
6. Run deterministic tests or independent reproduction for factual and code claims.
7. Present unresolved risks and dissenting views to the human decision-maker.
8. Log reviewer identity, model/version when available, inputs, outputs, and evidence references.

## Guardrails
No self-approval for privileged actions. Human authority is final; consensus cannot override policy.

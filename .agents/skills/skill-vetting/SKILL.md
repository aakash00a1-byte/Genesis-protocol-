---
name: skill-vetting
description: >
  Discover, classify, and vet candidate agent skills before proposing them
  for the Genesis catalog or activation.
triggers:
  - discover skills
  - skill catalog
  - vet agent skill
  - add skill
---

# Skill Discovery and Vetting

## Workflow
1. Search maintained upstream sources and record the exact repository and commit.
2. Classify the skill by domain, task, required tools, and overlap with existing Genesis capabilities.
3. Inspect license compatibility, metadata, prompt instructions, scripts, hooks, dependencies, and network behavior.
4. Map every permission to a concrete task requirement; mark unnecessary permissions as blockers.
5. Run static checks and isolated tests without secrets or production credentials.
6. Compare with existing skills and measure whether it adds a genuinely new capability.
7. Record provenance, version, license, risk, test evidence, and owner.
8. Add as quarantined/proposed; activation requires human approval.

## Guardrails
Never bulk-import a repository just because it is popular. Never execute unknown skills during discovery.

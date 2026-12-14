---
name: threat-modeling
description: >
  Threat-model Genesis features, APIs, agents, tools, and workflows using
  assets, trust boundaries, abuse cases, and testable mitigations.
triggers:
  - threat model
  - attack surface
  - trust boundary
  - abuse case
---

# Threat Modeling

## Workflow
1. Define system scope, deployment assumptions, actors, assets, and security objectives.
2. Draw data flows and trust boundaries, including user, agent, tool, plugin, storage, and external service boundaries.
3. Identify entry points, identities, privileges, secrets, and sensitive data flows.
4. Enumerate abuse cases: prompt injection, tool misuse, privilege escalation, tenant crossover, replay, SSRF, supply-chain compromise, and denial of service.
5. Rate likelihood and impact with stated rationale; avoid false precision.
6. Map each risk to a preventive control, detection signal, owner, and negative test.
7. Verify fail-closed behavior when authentication, policy, dependencies, or reviewers are unavailable.
8. Revisit the model after architecture or permission changes.

## Required output
Assets, trust-boundary diagram, threat register, mitigations, residual risks, and tests.

## Guardrails
Human approval remains mandatory for privilege, secret, deployment, and irreversible changes.

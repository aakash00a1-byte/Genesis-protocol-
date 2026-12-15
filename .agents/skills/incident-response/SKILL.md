---
name: incident-response
description: >
  Guide evidence-preserving response to security incidents affecting Genesis,
  its users, integrations, agents, or software supply chain.
triggers:
  - security incident
  - credential leak
  - compromised dependency
  - incident response
---

# Incident Response

## Workflow
1. Confirm scope and severity; distinguish observed facts from hypotheses.
2. Preserve logs, timestamps, commit SHAs, artifact hashes, and relevant evidence.
3. Contain exposure using the least disruptive approved action; obtain human authorization for credential rotation or service changes.
4. Identify affected identities, tenants, systems, versions, and time windows.
5. Trace initial access, persistence, privilege use, and possible data exposure.
6. Remediate root cause and verify with independent tests.
7. Restore services only after integrity checks and explicit authorization where required.
8. Produce a timeline, impact statement, evidence links, remediation, and lessons learned.

## Guardrails
Do not delete evidence or claim containment without verification. Do not publish secrets or sensitive incident details.

---
name: security-supply-chain
description: >
  Review third-party agent skills, plugins, packages, MCP servers, and CI
  dependencies for provenance, permissions, malicious behavior, and supply-chain risk.
triggers:
  - supply chain security
  - vet skill
  - third party plugin
  - dependency audit
  - MCP server security
---

# Security Supply Chain Review

Treat every external skill, plugin, package, and MCP server as untrusted until reviewed.

## Review sequence
1. Identify canonical repository, publisher, license, release tag, commit SHA, and maintenance history.
2. Read all instructions, manifests, scripts, hooks, install steps, and transitive dependencies.
3. Inventory requested permissions: filesystem, shell, network, browser, credentials, write APIs, and persistence.
4. Search for secret access, environment dumping, obfuscation, encoded payloads, dynamic downloads, and unexpected process execution.
5. Check dependency advisories, known malicious versions, signatures, provenance attestations, and lockfile pinning.
6. Run static checks and tests in an isolated, disposable environment with no credentials or production network access.
7. Produce a risk report with evidence, severity, affected files, and mitigations.
8. Keep the item quarantined until an authorized human approves activation.

## Guardrails
- A valid signature or attestation proves provenance, not benign intent.
- Never execute install scripts during initial inspection.
- Never grant broad permissions merely because a skill requests them.
- Do not auto-install, auto-enable, or auto-update third-party content.

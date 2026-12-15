---
name: knowledge-graph
description: >
  Design and validate knowledge graphs and retrieval workflows with source
  provenance, entity resolution, freshness, and contradiction handling.
triggers:
  - knowledge graph
  - GraphRAG
  - entity resolution
  - knowledge retrieval
---

# Knowledge Graph and Retrieval

## Workflow
1. Define entity types, relations, identifiers, provenance, and access boundaries.
2. Preserve source document, source span, timestamp, and extraction confidence for each fact.
3. Resolve entities conservatively; retain ambiguity rather than merging uncertain identities.
4. Model temporal facts and version changes instead of overwriting history.
5. Retrieve evidence with citations and distinguish direct source statements from inferred links.
6. Detect contradictions and stale facts; expose competing evidence to reviewers.
7. Test retrieval precision, recall, citation coverage, tenant isolation, and deletion propagation.
8. Keep graph updates auditable and reversible.

## Guardrails
A graph edge is not proof. Never convert an inferred relationship into a verified fact without evidence.

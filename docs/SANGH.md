# The AI Sangh: several models, one owner, no self-approval

The Sangh is the coordination layer for multiple models. It composes what the
repository already has instead of adding a second copy of it:

| Existing component | What the Sangh uses it for |
|---|---|
| `ai/provider_chain` | what is configured and reachable |
| `ai/council` (`LLMCouncil`, `CouncilResult`) | asking several members; `council_adapter.py` converts a result into Sangh analyses |
| `ai/independence` (`provider_family`, `assess`) | how many *independent* witnesses an agreement has (`is_evidence` is always `False`) |
| `research/ledger` | one append-only, hash-chained record for tasks, analyses and decisions |
| `research/verification` (`VerificationResult`, `IndependentVerifier`) | the only verification the Sangh counts as evidence |

## What it adds

1. **Identity per member** (`members.py`): a member is a provider/model pair with
   declared capabilities, a cost tier and a track record. Two models behind one
   upstream share a `family`, so they are one witness.
2. **Routing on evidence** (`router.py`): capability first, then reliability
   (Laplace-smoothed), then cost. When a second opinion is requested, a family
   that has not spoken yet is chosen even at lower reliability — independence is
   a filter, not a tiebreak. With no capable member it raises.
3. **Evidence-first resolution** (`deliberation.py`), three outcomes only:
   - `resolved_by_evidence` — a verification that passed **and** was independent,
     and verified analyses that do not contradict each other. One verified
     analysis beats any majority.
   - `consensus_unverified` — everyone agrees, nobody verified. Recorded as
     agreement, `owner_required=True`, never called true.
   - `unresolved` — disagreement without evidence. The disagreement is stored
     verbatim (member ids, similarity, excerpts) and cannot be averaged away.
   `is_proof` is `False` in every outcome.
4. **Owner authority** (`authority.py`): only a configured owner (`GLUTEN_OWNER_IDS`)
   may accept a resolution that evidence did not decide. An `unresolved` task
   cannot be approved as if it were answered, approving an unverified result
   requires a written `note`, and the agent has no self-approval path
   (`self_approve` raises). With no owner configured, every decision is refused —
   fail closed. Every acceptance records `decided_by`: `"owner"` for a human
   decision, `"evidence"` when an independent verification decided it and no
   owner identity was involved. An evidence decision never names an owner.

   An evidence decision needs the **deliberation that produced it**
   (`accept(..., deliberation=d)` or `accept_deliberation(d)`). The Sangh
   re-resolves the deliberation itself and refuses unless it produces exactly
   the resolution handed in. `owner_required=False` is a dataclass field, so on
   its own it proves nothing; a hand-built `Resolution` cannot claim that
   evidence decided it.

   **Evidence must come from the research verifier.** `Analysis.verification`
   takes a canonical `research.verification.VerificationResult`, never a dict.
   A dict — even a complete-looking one naming a checker, a producer and a
   method — is caller-populated strings and is refused: it says a check happened
   without there being one. `passed` and `independent` are *derived* properties
   on the canonical result, and `is_evidence()` re-executes its recomputation
   (`rerun()`) before counting it. So a hand-built result with no recomputation,
   a result whose recomputation does not reproduce, a producer verifying itself
   and a check that runs the producer's own method are all not evidence.
   `Deliberation.add()` accepts only `Analysis` objects, and the resolver calls
   the module-level `is_evidence()` rather than the object's own `verified`
   property, so a duck-typed impostor or a lying subclass counts for nothing.

   **A task is decided once.** `accept()` refuses a task that already carries a
   decision (replay), refuses a resolution whose `task_id` differs from the
   deliberation's, and refuses a resolution that no longer matches its
   deliberation (analyses added after the resolution was produced).
5. **History** (`history.py`): every registration, routing decision, analysis,
   resolution and owner decision lands in the same hash-chained ledger as the
   research engine. Each analysis entry also records `registered_member`, so a
   contribution from an identity outside the roster is visible rather than
   implied. Failures are recorded too; `verify()` reports the first tampered
   entry.

## Boundaries

- No method merges, deploys, pushes, changes a rule, grants a permission or
  approves the agent's own work. `tests/test_sangh.py` asserts the absence of
  those method names on `Sangh`.
- The Sangh does not call providers itself. `LLMCouncil` does that; the adapter
  converts its result, so a deliberation can be tested without a network.
- Agreement is reported with its independence, never as proof. That is the
  difference between a panel and a vote.

## Using it

```python
from genesis_protocol.sangh import Analysis, OwnerAuthority, Sangh, SanghHistory, SanghMember

sangh = Sangh(history=SanghHistory("data/sangh/history.jsonl"),
              authority=OwnerAuthority(["<owner-id>"]))

sangh.register(SanghMember("gemini", "gemini", "gemini-2.5-flash", ["reasoning"], cost_tier=1))
sangh.register(SanghMember("groq", "groq", "openai/gpt-oss-120b", ["reasoning"], cost_tier=1))

decision = sangh.route("task-1", "reasoning")
resolution = sangh.deliberate("task-1", [
    Analysis("gemini/gemini-2.5-flash", "gemini", "gemini-2.5-flash", "..."),
    Analysis("groq/openai-gpt-oss-120b", "groq", "openai/gpt-oss-120b", "..."),
])

if resolution.status != "resolved_by_evidence":
    sangh.accept(resolution, owner_id="<owner-id>", decision="approved", note="checked by hand")
else:
    sangh.accept_deliberation(deliberation)   # re-resolved and checked by the Sangh
```

Or from an existing council result:

```python
from genesis_protocol.sangh import resolve_council
resolution = resolve_council("task-1", council_result)
```

## Tests

`tests/test_sangh.py` — 29 cases: identity, routing, majority-is-not-proof, one
verified analysis beating a majority, correlated families, recorded
disagreement, conflicting verified analyses, owner-only decisions, fail-closed
with no owner, tamper detection, no privileged methods, and the council bridge.

```bash
python3 -m pytest tests/test_sangh.py -q
```

# External Agent Skill Candidate Review — 2026-12-14

## Review policy

Genesis may discover skills broadly, but must not bulk-install them. A skill is
instruction-only unless its scripts, dependencies, permissions and execution path
have been independently reviewed and explicitly connected to the runtime. No
untrusted script is executed during discovery.

## Candidates checked

| Project | License / scope observed | Risk and overlap | Decision |
|---|---|---|---|
| [janestreet/agent_skills](https://github.com/janestreet/agent_skills) | MIT; one `socratic-tutor/SKILL.md`; source commit `45a7e47ad18b692e0df94df5619bc38b482f3d51` | Text-only; no scripts, packages, network or filesystem permissions | Added as instruction-only with upstream LICENSE and SOURCE record |
| [K-Dense-AI/scientific-agent-skills](https://github.com/K-Dense-AI/scientific-agent-skills) | Repository MIT; 165 science skills and 100+ scientific databases are advertised; each skill can declare its own license | Individual licenses may differ; skills may contain scripts, database/API integrations and dependencies | High-value science candidate. Do not bulk import. Review each selected skill's metadata, scripts, dependencies, data flow and license first |
| [mvanhorn/last30days-skill](https://github.com/mvanhorn/last30days-skill) | MIT; multi-source social/news research across Reddit, X, YouTube, TikTok, HN and other sources | README documents external services, Node/Python dependencies, browser sessions and optional provider credentials | Not enabled by default; conflicts with free-tier/no-new-credentials guardrails unless separately approved |
| [KKKKhazix/khazix-skills](https://github.com/KKKKhazix/khazix-skills) | MIT; seven published skill folders | Includes multi-model collaboration and storage analysis; inspect network, file-system and provider-key behavior per skill before importing | Candidate only; no scripts or skills imported |
| [mattpocock/skills](https://github.com/mattpocock/skills) | MIT; broad engineering and productivity collection | Significant overlap with existing code-review, testing, PR and development skills; adding the whole bundle would create duplicates | Compare selected skills against the current 61 before considering any import |
| [obra/superpowers](https://github.com/obra/superpowers) | MIT; agentic skills framework and software-development methodology | Primarily workflow/instruction framework; overlaps planning, review and implementation processes already represented | Candidate for later comparative evaluation, not installed |

## Runtime boundary

- `.agents/skills/*/SKILL.md` is an instruction-pack catalog.
- Genesis's `SkillPackRegistry` reports these as `instruction_only`,
  `execution_ready=false`, and `enabled=false`.
- `/api/agent/skill` returns HTTP 409 for instruction-only packs. Keep this
  fail-closed behavior.
- Executable Python skills are a separate registry with seven domains:
  coding, file management, web browser, automation, devops, specialized and document.
- The repository already has read-only skill registry/search/health/validate/
  dependency-map tools. Do not confuse catalog visibility with tool execution.

## Next safe integration steps

1. Compare each selected upstream skill to the current 61 packs and seven runtime domains.
2. Pin the exact upstream commit and preserve its license and attribution.
3. Review all scripts statically; identify every network destination, file path,
   environment variable, subprocess and requested permission.
4. Import only the text/reference material needed; leave scripts out until an isolated,
   permission-scoped adapter and tests exist.
5. Add a regression test proving the new pack is discoverable but remains
   non-executable until that adapter is separately approved.
6. Require CI and human review before merge. No deployment is performed by this PR.

## Sources consulted

- https://github.com/janestreet/agent_skills
- https://github.com/K-Dense-AI/scientific-agent-skills
- https://github.com/mvanhorn/last30days-skill
- https://github.com/KKKKhazix/khazix-skills
- https://github.com/mattpocock/skills
- https://github.com/obra/superpowers

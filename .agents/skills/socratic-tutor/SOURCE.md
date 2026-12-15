# Source and security review

- Source repository: https://github.com/janestreet/agent_skills
- Source commit pinned: `45a7e47ad18b692e0df94df5619bc38b482f3d51`
- Original file: `socratic-tutor/SKILL.md`
- License: MIT; see adjacent `LICENSE`.
- Imported as: instruction-only. No Python/JS scripts, executables, dependencies,
  network calls, credentials, filesystem access or tool permissions are included.
- Runtime status: discoverable by Genesis `SkillPackRegistry`; intentionally not
  executable through `/api/agent/skill` (HTTP 409) until a separately reviewed
  execution adapter exists.
- Review note: the skill is user-invoked tutoring guidance, not a general-purpose
  answer override. One-off explanations should remain normal answers.

# Genesis UI and Skills Audit — 2026-12-14

## Scope and evidence

Read-only inspection of the `main` tree at `bb7da0b4bcb425c476ae36fee73ab78ae80c3927`.
Sources inspected: `web/app.py`, `web/templates/base_v4.html`, all page-template paths in
`web/templates/`, `web/static/js/{stitch,holo-core,holo-data,views}.js`,
`web/templates/{control_room_home,holo_lattice,_holo_hero,feature_panel}.html`,
`.agents/skills/`, and `genesis_protocol/skills/__init__.py`.

This is a source-tree audit, not a live-browser or runtime verification. No claim is made
that every button works or that production routes are healthy.

## Inventory

| Surface | Count | Evidence / interpretation |
|---|---:|---|
| HTML templates | 27 | Includes shared layouts, partials, auth and error templates |
| Primary navigation entries | 18 | 17 normal entries plus conditional admin Control Room |
| Navigation sections | 4 | Science, Instruments, System, Restricted |
| Feature-page registrations | 12 | `_FEATURE_PAGES` in `web/app.py` |
| Top-level `.agents/skills` folders / SKILL.md packs | 61 | Each current folder contains a SKILL.md; not proof of executable skills |
| Runtime skill categories | 7 | coding, file_management, web_browser, automation, devops, specialized, document |

### Navigation-to-page mapping

| Navigation label | URL | Template / handler |
|---|---|---|
| Command | `/dashboard` | `control_room_home.html` |
| Overview | `/` | `index_v4.html` |
| Console | `/chat` | `chat.html` |
| Knowledge | `/knowledge` | `knowledge.html` |
| Memory | `/memory` | `memory.html` |
| History | `/history` | `history.html` |
| Lattice | `/holo/lattice` | `holo_lattice.html` |
| Agent | `/agent` | `agent_workspace.html` |
| Skills | `/skills` | `agents.html` |
| Roles | `/roles` | `roles.html` |
| Models | `/models` | `models.html` |
| Tools | `/tools` | `tools.html` |
| Capabilities | `/capabilities` | `capabilities.html` |
| Files | `/files` | `files.html` |
| Voice | `/voice` | `voice.html` |
| Prompts | `/prompts` | `prompts.html` |
| Settings | `/settings` | `settings.html` |
| Control Room | `/admin` | `admin.html` (admin-only) |

Compatibility route `/agents` renders the same `agents.html` template as `/skills`.
The 12 feature routes are registered from `_FEATURE_PAGES`, rather than each having
an individual `@app.route` decorator.

Other page templates/routes exist outside the primary navigation, including auth,
error, Infinity and roadmap surfaces. They must be included in a complete route and
accessibility pass rather than silently counted as primary navigation pages.

## Holographic / 3D findings

- The shared shell loads multiple full-site stylesheets and animation scripts
  (`app.css`, `views.css`, `stitch.css`, `holo.css`, `cinematic.css`, `alien.css`).
  This creates a bundle/performance review requirement.
- At the audited baseline, `stitch.js` and the original `holo-core.js` used 2D Canvas. This branch replaces the Control Room `holo-core.js` renderer with WebGL; `stitch.js` and the per-page hero renderer in `holo.js` remain Canvas-based.
- The Control Room hero labels its central scene “Schematic” and explicitly says it
  is not live telemetry. The baseline core renderer was 2D Canvas; this branch adds a
  WebGL wireframe planetary-network scene with a static 2D fallback.
- The Lattice page has an interactive perspective projection, drag/zoom and node scan,
  but it is drawn through a 2D canvas context. It is a projected 3D-style visualization,
  not a GPU-backed WebGL scene.
- `_holo_hero.html` allows an endpoint-backed status chip, and explicitly labels
  scenes without a source as schematic. Preserve that truthfulness.

**Gap at audit time:** the requested central rotating Earth/network scene and reusable,
genuinely 3D interactive scenes for major pages were not demonstrated by the original
core renderer. A progressive WebGL planetary-network renderer has since been added to
the Control Room core canvas on this branch. It includes a low-power WebGL context,
reduced-motion handling, visibility/intersection pausing, a capped device-pixel ratio,
and a static 2D fallback when WebGL is unavailable. The page caption remains explicit
that this is a schematic, not live telemetry. This change is not yet browser-tested or
CI-verified, and it does not yet provide distinct 3D scenes across all major pages.

## Skills findings

- There are now 61 top-level skill folders under `.agents/skills`; all 61 contain a `SKILL.md` at this audit point. The new `socratic-tutor` pack is pinned to Jane Street's MIT-licensed source commit and includes upstream attribution and license.
- `genesis_protocol/skills/__init__.py` separately loads seven Python skill domains.
  The markdown skill folder count and the Python runtime-domain count are different
  inventories and must not be added together as if they were equivalent.
- Markdown instructions are not executable integrations. The added `socratic-tutor` pack is discovered as instruction-only and remains non-executable. Each candidate needs
  provenance, license, dependency, script and permission review before runtime enablement.
- The existing skill registry should be the execution boundary. Do not dynamically
  import or execute arbitrary scripts from a skill folder.
- The registry's default loader imports the seven domain modules; it does not, in this
  file, load the 61 markdown folders as executable Python modules.

## Work required next

1. Build a route/template/access matrix for every route, including authentication,
   admin authorization, compatibility routes and unlinked pages.
2. Enumerate nested controls for each page and verify each action against its API,
   HTTP method, permission and error state. Add browser-level smoke tests for dead links,
   dead buttons, keyboard use and mobile layout.
3. Browser-test the new progressive WebGL Control Room scene on desktop and mobile;
   verify context-loss/error handling, reduced motion, visibility pause, fallback,
   resizing and GPU/resource use. Extend scene presets to the other major pages only
   after the first scene passes those checks.
4. Reuse small scene presets across pages; bind every live visual to an actual endpoint.
   Keep owner-only controls off public/mobile surfaces and never display invented telemetry.
5. Inventory the 61 skill folders by manifest, source, license, dependencies, scripts,
   requested permissions and overlap with the seven runtime domains. Only reviewed,
   allow-listed tools should be executable.
6. Run the project's actual CI and browser/mobile tests before claiming implementation
   complete. This audit itself has not run those tests.

## Guardrails

- No paid API or paid credits.
- No secrets, permission, or deployment configuration changes.
- No direct push to `main`.
- PR review and CI evidence before merge; human approval before merge/deploy.
- Security-first, fail-closed behavior; report unavailable states honestly.

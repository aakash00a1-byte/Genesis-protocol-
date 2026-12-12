> **Archived snapshot.** These counts were read from the code and probed
> against the live Space on 2026-12-10. The UI has moved since (the working
> name lost its year, `/holo/lattice` gained a 3D view, pages were added), so
> re-count before relying on any number here. The findings about *shape* -
> the backend being far larger than the UI, and several competing themes -
> are the part that is still worth reading.

# Holo UI — phase 0 audit (snapshot, 2026-12-10)

What actually exists in the web application today, what each surface can really
show, and what the transformation is therefore allowed to claim.

Every number below was read from the code or probed against the live Space
(`https://genesisno-genesis-automaton.hf.space`) as a **non-owner** user on
2026-12-10. Nothing here is estimated.

## 1. Shape of the application

| Thing | Count | How it was counted |
|---|---|---|
| URL rules | 169 | 159 `@app.route` + 10 loop-registered feature pages |
| HTML pages | 20 | pages that render a template |
| Redirects | 2 | `/gemini`, `/ultra` → `/chat` |
| Non-HTML endpoints | 3 | `/logout`, `/manifest.webmanifest`, `/sw.js` |
| API routes | 144 | everything under `/api` |
| Template files | 25 | 20 pages + `error.html` + 2 layouts + 2 partials |
| CSS files | 8 | `app`, `cyberpunk`, `stitch`, `cinematic`, `control-room`, `views`, `alien`, `style` |
| JS files | 7 | all Canvas 2D — **no WebGL, no three.js anywhere** |

Two facts set the whole plan:

1. **The backend is about five times larger than the UI shows.** Only 13 API
   groups (~35 routes) are consumed by a page. **42 groups / ~100 routes have no
   UI at all** — the security, mission, autonomy, recovery, evolution,
   coordination, audit, trust, research and timeline engines are already built
   and reachable only by hand.
2. **There are 4–5 competing visual themes** (`cyberpunk`, `stitch`,
   `cinematic`, `control-room`, `alien`). A "unified design system" therefore
   means **consolidating**, not adding a ninth.

## 2. The 20 pages and what each can really show

| Page | Data source(s) | State |
|---|---|---|
| `/` Overview | status, identity, capabilities, version | real |
| `/chat` Console | `/api/chat`, diagnostics | real |
| `/agent` Agent workspace | agent/tasks, agent/run, chat | real |
| `/memory` | memory (8 routes), search, conflicts | real |
| `/knowledge` | knowledge, knowledge/search | real |
| `/agents` (Skills) | skills | real |
| `/history` | chat/conversations | real |
| `/capabilities` | capabilities | real |
| `/settings` | capabilities, identity, status | real |
| `/dashboard` | status, identity, version | real |
| `/infinity`, `/infinity/roadmap` | infinity/status, infinity/roadmap | real |
| `/admin` | admin/stats, users, logs, research | real, owner-only |
| `/login`, `/register` | auth | real |
| `/models` | **only** `/api/identity` | thin — no per-model state API |
| `/tools` | **only** `/api/capabilities` | thin — no per-tool API |
| `/files` | **only** `/api/capabilities` | **no backend** — no `/api/files` exists |
| `/voice` | `/api/chat` | **no backend** — no `/api/voice` exists |
| `/prompts` | **only** `/api/identity` | **no backend** — no `/api/prompts` exists |

The last three are the honest "not implemented" list. They must show that
plainly instead of a decorative hologram.

## 3. Live probe of every GET API (94 endpoints, non-owner session)

| Result | Count | Meaning |
|---|---|---|
| 200 | 60 | returns real data to a signed-in user |
| 403 | 26 | owner-only, correctly gated |
| 401 | 7 | secret-gated (`/api/telegram/*`) |
| 400 | 4 | needs a path parameter (probe used the literal `<id>`) |
| 500 | **0** | nothing is broken |

### Usable by any signed-in user (200)

`status`, `identity`, `capabilities`, `health`, `version`, `stats`, `state`,
`entity`, `constitution`, `memory`, `knowledge`, `skills`, `chat`, `history`,
`agent/tasks`, `infinity`, `crypto`, `live-info`, `github`, `railway`, `garden`,
`survival`, `trust`, `lessons`, `dream`, `continuity`, `preservation`,
`proposals`, `relationship`, `sangh/status`, `research/status`,
`research/benchmark`, `user`, `auth`

### Owner-only (403) — a page may exist, but must show "owner only"

`admin`, `agents`, `audit`, `autonomy`, `backup`, `coordination`, `diagnostics`,
`evolution`, `guardian`, `investigation`, `mission`, `recovery`, `debug`,
`research/datasets`, `sangh/history`

### Secret-gated (401)

`telegram/queue`, `telegram/commands`, `telegram/tasks`

## 4. What GLUTEN decided (live dialogue, 2026-12-10)

Asked over `/api/chat` in autonomous mode (`gemini`, quality 0.925):

> "Pehle 6 pages ki priority yeh rakho: agents hub, mission control, system
> evolution, live telemetry, security guardian, aur recovery console.
> Owner-only groups ke pages zaroor banao jahan saaf likha ho ki woh sirf
> guardian ke liye hain taaki visibility rahe. Design ke liye dark core aur
> agent glow theek hai, bas shell ko thoda minimal rakho taaki heavy na lage."

Two decisions follow from that, and they are the project's rule:

- Owner-gated pages **are** built. They show the gate honestly ("owner only"),
  never invented data. The admin is the primary user, so these are the pages he
  will actually open.
- The shell stays light: depth and glow come from a few layered canvases, not
  from a heavy 3D engine.

## 5. Design language — derived from this codebase, not borrowed

| Layer | Metaphor | Comes from |
|---|---|---|
| Core | **Absorber** — mass grows with what it has stored | `GENESIS → GLUTTONY → GLUTEN` |
| Satellites | **Sangh** — one light per agent, distance by grant depth | `agentic/identity_registry`, `coordination` |
| Shell | **Immune** — rings tighten when a threat is recorded | `guardian/` |
| Flow | **Mission** — a directed path that stops when unverified | `mission/` |

No third-party palette, character or logo is used. Depth, parallax, wireframe
and bloom are craft, not identity.

## 6. Phases

| Phase | Deliverable | Gate |
|---|---|---|
| **P0** | This audit + design tokens + preview (no page touched) | review |
| P1 | Shared shell (rail, panel, transitions) + Control Room home | screenshots + `verify_all.sh` |
| P2 | The six pages GLUTEN picked | each page proves its API call |
| P3 | Chat, History, Knowledge, Memory, Settings, Dashboard, Admin, Infinity | regression |
| P4 | Remaining unexposed groups with real data | only where data is real |
| P5 | Perf, mobile, a11y, security pass, final report | full suite green |

Rule for every phase: **if the API is not real, the page says so.**

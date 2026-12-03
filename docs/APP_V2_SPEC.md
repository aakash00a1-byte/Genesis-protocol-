# App v2 — spec (locked 2026-12-02)

Owner's decisions, recorded so implementation does not drift. Architecture is
unchanged: **HF Space hosts the backend, GitHub owns the source, the Android app
is a client**. Firebase does not replace anything.

## Roles

| Role | How the account exists | What it can reach |
|---|---|---|
| **public user** | self-register (`/api/auth/register`) or invited, then sign in | own chat, own memory, own status |
| **admin** | already seeded from `ADMIN_PASSWORD`; **login only, no signup** | everything a user has, plus the admin panel |
| **owner** | admin whose id is in `GLUTEN_OWNER_IDS` | restricted tools, memory verify, guardian/defence, agent code execution |

Admin credentials are pre-set (the Space's `ADMIN_PASSWORD`). The app never
offers a "become admin" path, and the role is read from the users row on every
request - never from the token payload.

## Auth flows

1. **Admin**: open app -> Sign in -> username + password -> lands on Chat; an
   **Admin** tab appears because `role == "admin"`.
2. **Public user**: open app -> "Create an account" -> register -> signed in
   immediately (the API returns a token) -> Chat.
3. **Invite (optional, both paths allowed)**: an admin creates an invite code;
   the register screen accepts an optional invite code. Public signup stays
   open even without a code.

## Screens

Public (every signed-in account):

- **Auth** - sign in / create account / server URL
- **Chat** - GLUTEN with tools and autonomous mode
- **Status** - identity, capabilities, server (live values only)
- **Memory** (new) - own memories: list, add, recall, delete
- **Settings** (new) - change password, sign out

Admin only (hidden when `role != "admin"`):

- **Users** - list, usage count, activate/deactivate
- **Usage** - totals, per-model calls, recent errors
- **Loop** (new) - **read-only** view of the Genesis autonomy loop
- **Invites** (new) - create, list, revoke codes

Owner only (read-only, P2): guardian status, autonomy/bounded budget status.

## The Loop screen

The self-improvement loop runs on **GitHub Actions**, not in the Space. The app
shows it read-only, fed by a new Space endpoint `GET /api/admin/loop` that reads
`api.github.com` and the command queue:

- open agent PRs (number, title, age, checks state)
- last runs of `self-improve.yml`, `keepalive.yml`, `deploy-space.yml`
  (status, conclusion, started, duration)
- pending `/approve`, `/reject`, `/do` commands waiting in the Space queue
- last completed cycle: what it proposed, what landed

**No approve/merge/deploy button in the app.** Those stay on Telegram and the
web. The app is a window, not a cockpit - a lost phone must not be able to merge
to production.

Refresh: poll every 15s while the screen is open. There is no `/ws` route and we
are not adding a WebSocket for this; polling is enough and cheaper to reason
about.

## API map

Already exists (no backend change needed):

```
POST /api/auth/login            POST /api/auth/register      POST /api/chat
GET  /api/identity              GET  /api/capabilities       GET  /api/status
GET  /api/memory  POST /api/memory  PATCH/DELETE /api/memory/<id>
GET  /api/memory/search         GET  /api/memory/conflicts
GET  /api/admin/stats           GET  /api/admin/users
POST /api/admin/users/<id>/toggle                            GET /api/admin/logs
```

New endpoints this spec adds:

```
GET  /api/admin/loop                    # read-only loop dashboard (admin)
POST /api/auth/change-password          # self-service, requires current password
POST /api/admin/invites                 # create code (admin)
GET  /api/admin/invites                 # list, never the raw code
POST /api/admin/invites/<id>/revoke     # revoke (admin)
POST /api/auth/register                 # accepts optional "invite_code"
```

## Security invariants (do not weaken)

- `admin_required` and `login_required` both accept the signed mobile token and
  rebuild the session from the users row (see AGENTS.md).
- Unknown or deactivated account -> 401. A bad token is never rescued by a
  session cookie.
- Public users never reach restricted tools, memory verify, guardian or code
  execution. Policy is fail-closed: no `GLUTEN_OWNER_IDS` means nobody gets them.
- The app exposes **no** privileged operation: no merge, no deploy, no secret
  change, no permission grant.
- Invite codes: stored hashed, single use, expiry, revocable; the raw code is
  shown once at creation and never listed again.
- `change-password` requires the current password and invalidates other tokens
  (bump a per-user token epoch).
- Per-user chat rate limit already applies (100/day for non-admins).

## Phases

**P1 (next)** - Memory + Settings screens, admin Users/Usage, Loop screen with
`/api/admin/loop`, invites backend + admin Invites screen, `change-password`.

**P2** - Skills screen, agent run/plan UI, owner-only guardian/autonomy panels,
loop detail view (per-PR checks).

**P3** - Public polish and Play Store: app signing keystore in repo secrets,
store listing, privacy notes. Sideload APK is the shipping path until then.

## Acceptance (P1)

- Admin logs in with the pre-seeded password and sees Users, Usage, Loop, Invites.
- A fresh user registers, chats, and can only ever read their own memory.
- A non-admin calling every `/api/admin/*` route gets 403, never 401 and never data.
- `GET /api/admin/loop` returns real GitHub data or an honest "unavailable" -
  never a fabricated cycle.
- Suite stays green (`bash scripts/verify_all.sh`).

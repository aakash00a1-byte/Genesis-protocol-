# Genesis Android client

Kotlin + Jetpack Compose - Google's Android stack. No Expo, no EAS, and no
`google-services.json` needed to build.

The app is a thin client for the deployed backend; it holds no keys and no
business logic:

| Tab / screen | Endpoints |
|---|---|
| Sign in | `POST /api/auth/login` -> `{success, token, user}` |
| Create account | `POST /api/auth/register` |
| Chat | `POST /api/chat` with `Authorization: Bearer <token>` -> `{response, provider, model}` |
| Status | `GET /api/identity`, `GET /api/capabilities`, `GET /api/status` |
| Status (admin only) | `GET /api/admin/stats` -> users, model usage, errors |

The bearer token is the backend's HMAC-signed
`genesis_mobile_<id>_<issued_at>_<sig>` (30-day expiry). It lives in the app's
private preferences, so a copied file cannot mint a new one. A `401` sends the
user back to sign-in.

## Build

```bash
cd android
./gradlew assembleDebug     # app/build/outputs/apk/debug/app-debug.apk
```

CI does the same on every push that touches `android/`
(`.github/workflows/android.yml`) and uploads `genesis-debug-apk`. **No
repository secret is required** - that is the difference from the removed Expo
build, which could never authenticate without `EXPO_TOKEN`.

### Download and install the CI APK

1. Open the successful **Android APK** workflow run in GitHub Actions.
2. In **Artifacts**, download `genesis-debug-apk` and extract the ZIP.
3. On the Android phone, open `app-debug.apk`; allow installs from that source
   if Android asks, then install.
4. Launch **Genesis** and sign in. The default server is the live HF Space.

This CI artifact is a **debug APK** for sideloaded testing. It is not a
Play-Store release and is not signed with a long-term release key. Do not
publish it as a production release. A Play-Store/release build needs a
separately managed signing key and an owner-approved release process.

## Server address

Defaults to `https://genesisno-genesis-automaton.hf.space` and is editable on the
sign-in screen, so a local `python web/app.py` works for testing.

## Design system

OpenHands-inspired, dark only - there is no light scheme on purpose.

| Token | Hex | Use |
|---|---|---|
| Background | `#08070B` | app + screen background |
| Surface | `#12101A` | cards, input fields |
| Surface high | `#1A1724` | assistant bubbles, selected nav item |
| Border | `#2A2438` | 1dp card and field borders |
| Purple | `#A855F7` | primary action, user bubble, selected tab |
| Purple deep | `#7C3AED` | admin card border |
| Purple soft | `#C4B5FD` | focused field label |
| Yellow | `#FFE165` | section labels, links, cursor, wordmark dot |
| Text | `#F5F3FF` | body copy |
| Text muted | `#A79FB8` | labels, placeholders |
| Danger | `#FF6B6B` | errors |

Tokens live in `ui/Theme.kt` (`GenesisPalette`); the shared pieces -
`GenesisWordmark`, `SectionLabel`, `GenesisTextField`, `PrimaryButton`,
`AccentTextButton`, `GenesisCard` - live in `ui/Components.kt`. Add a new
screen by composing those, not by inventing colours or one-off buttons.
Server values are rendered in monospace so data does not read like prose.

## Status tab

Every value comes from the server at request time - the screen has no hardcoded
status line, provider name or model name, and a value the server does not report
shows as `-`. The **Admin** card appears only when the signed-in account has
`role == "admin"` (the backend returns it in the login response).

## Not included yet

Firebase (FCM push, Crashlytics) is deliberately absent: it needs
`google-services.json` from the owner's Firebase project. Add it when push
notifications are wanted, and keep Firebase out of hosting - the HF Space stays
the backend.

## Stitch design system (2026-12-03)

The approved screens come from `stitch_genesis_ai_control_center.zip` at the repo
root. Tokens live in `ui/Theme.kt` (`GenesisPalette`, `GenesisType`) and match
`genesis_design_system.md` exactly:

- background `#08070B`, surface `#12101A`, surface-container `#1A1724`, high `#242033`
- primary `#A855F7`, primary-deep `#7C3AED`, primary-container `#2C0051`
- accent `#FFE165`, accent-container `#3A3000`
- outline `#4D4354`, outline-variant `#2C263B`
- success `#34D399`, error `#FF5449`
- fonts: Albert Sans (display/headline), Commissioner (body/label), Source Code Pro (mono)

Dark only. Every telemetry value carries a provenance tag (`LIVE`, `HISTORICAL`,
`UNAVAILABLE`) and every scientific item carries `VERIFIED`, `HYPOTHESIS`,
`SIMULATION`, `EXPERIMENT` or `UNRESOLVED`. A screen with no backend source shows
an explicit UNAVAILABLE notice; it never renders invented numbers.

### Screens and their backend source

| Screen | Shell | Backend |
|---|---|---|
| Public Welcome & Auth | public | `POST /api/auth/login`, `POST /api/auth/register` |
| Admin Login (gateway) | auth | same login, refused unless `role == admin` |
| Public Home | public | `/api/identity`, `/api/research/status`, `/api/knowledge` |
| Discovery Explorer | public | `/api/investigation/domains` (owner-only), `/api/research/datasets` |
| Research Explorer | public | `/api/research/status`, `/api/research/datasets` |
| Unknown Archive | public | none - explicit UNAVAILABLE |
| Knowledge Library | public | `/api/knowledge`, `/api/knowledge/search` |
| Ask Genesis | public | `POST /api/chat` |
| Collaboration Hub | public | none - no submission endpoint |
| My Contributions | public | none - no submissions store |
| Personal Memory | public | `/api/memory` GET/POST/DELETE, `/api/chat/history` |
| Profile & Privacy | public | `/api/auth/me`, `/api/memory` |
| Control Room | admin | `/api/admin/stats`, `/api/identity`, `/api/github` |
| Mission Overview | admin | `/api/mission/status` (owner-only) |
| Autonomy Loop | admin | `/api/github`, `/api/autonomy/status`, `/api/evolution/status` |
| Research Monitor | admin | `/api/research/status`, `/api/research/datasets` |
| AI Sangh | admin | `/api/sangh/status`, `/api/sangh/history` |
| Genesis Console | admin | `POST /api/chat` |
| Evidence & Reports | admin | `/api/research/datasets`, `/api/knowledge` |
| Users & Errors | admin | `/api/admin/users`, `/api/admin/logs`, toggle |
| Memory & Health | admin | `/api/identity`, `/api/capabilities`, `/api/skills`, `/api/memory` |

Read-only by construction: the only writes the app can make are chat, memory
add/delete and the admin user toggle. No merge, deploy, secret or permission
route is reachable from the app.

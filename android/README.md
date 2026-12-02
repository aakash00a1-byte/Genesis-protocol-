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

# Expo mobile app removed 2026-12-01

Historical record only.

## Why

The owner does not want the Expo toolchain. The app was an Expo-only scaffold
(`expo ~52`, `eas.json`, `expo-status-bar`, EAS build), it never produced a
signed APK (`EXPO_TOKEN` was never set), and the Android app is now planned for
later with Google's tooling instead (Stitch for design, AI Studio for Gemini
prompts, Firebase only for FCM/Crashlytics). Nothing else in the product
imported it: the Python suite never touches `mobile-app/`.

## Removed

- `mobile-app/` - 31 files (8 screens, api client, auth/theme contexts, assets,
  `app.json`, `eas.json`, `package-lock.json`)
- `.github/workflows/mobile-build.yml` - Node/TypeScript static checks
- `.github/workflows/mobile-apk.yml` - manual EAS APK build
- `MOBILE_APP_GUIDE.md`
- the `mobile-app/node_modules/` and `mobile-app/.expo/` lines in `.gitignore`

## Kept on purpose

The backend mobile API is untouched: `_issue_mobile_token` /
`_verify_mobile_token` (HMAC-signed, 30-day expiry) and the `Bearer
genesis_mobile_<id>_<issued_at>_<sig>` path on `/api/chat`. Any future native
client uses it, and `tests/test_mobile_token_auth.py` pins the contract.

## Restore

```bash
# the last commit that still contained the app
git checkout 5bd1ad6bd19470b2fa485b9d8a05048fc1ab023d -- mobile-app MOBILE_APP_GUIDE.md \
  .github/workflows/mobile-build.yml .github/workflows/mobile-apk.yml
```

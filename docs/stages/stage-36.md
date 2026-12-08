# Stage 36: Android app skeleton

Date: 2026-12-08 · Status: done, committed 2026-12-08

Plan accepted on 2026-12-08:
1. the Android SDK installed on this PC (NEEDS_FROM_ME item 5);
2. Android 8.0 (API 26) as the oldest version;
3. Jetpack Compose;
4. GitHub Actions CI on every push.

## What was found while building

- **Java and the Gradle download.** Java on this PC times out connecting to
  `release-assets.githubusercontent.com`, where Gradle's zip lives, although curl gets through.
  The zip was fetched with curl, its SHA-256 checked, and put in the wrapper's folder. The
  wrapper pins the checksum.
- **API 37.1 or later.** Compose 1.13 needs it, so the app compiles against API 37.2. It still
  runs on Android 8.0 and up.
- **The Kotlin core matched Python on the first run,** including Python's float repr and the
  real Mumbai pack slice: 6 vector tests, 5 pack-store tests.

## What changed

- `android/`: Gradle project.
  - `core`: Canonical, Signatures, RoutePack, Polyline, AlertPhone, PackStore, with 11 tests.
  - `app`: one Compose screen with a TEST banner.
  - Gradle wrapper and version catalog.
- `scripts/android_vectors.py`: the cross-language vectors and the app's trusted pack keys.
- `tests/test_android_vectors.py`: 6 tests. The vectors say what Python says; the test keys
  are never real; the app trusts only `hzp-` keys; the TEST banner is present.
- `.github/workflows/android.yml`: core tests and a debug APK on every push to `android/`.
- Docs: `docs/android.md`, README, CLAUDE.md, ROADMAP row 36, NEEDS_FROM_ME item 5 (done).

## Not done / limits

- **Not run on a device or emulator:** phones are item 7.
- **No GPS-to-cell lookup:** that comes with Stage 38.
- **No release signing.**

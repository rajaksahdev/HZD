# Android app (Stage 36 skeleton)

`android/` is the phone app, package `org.hazardlens.app`. Settings:
- **Oldest Android:** 8.0 (API 26).
- **UI toolkit:** Jetpack Compose.
- **Build target:** compiled against API 37.2.
- **Tools:** Gradle 9.9.3, Android Gradle Plugin 9.5.3, Kotlin 2.5.0.

The skeleton can:
- download a region's signed route pack (Stage 35);
- check it exactly as the server's Python does, and keep it offline;
- show the routes of a cell for each hazard profile.

Every screen carries a red **TEST** banner. Since Stage 37 the app also receives alerts (Firebase or a
pull from the API) and rings a full-screen alarm for red: `docs/alarm.md`. Since Stage 38 it
works out its own H3 cell and acts only on alerts for its wards: `docs/targeting.md`. Since Stage 39
it shows an offline escape map with guidance along the route: `docs/escape_map.md`.

```bash
cd android
./gradlew :core:test                 # the checks, against Python's vectors (plain JVM, no SDK)
./gradlew :app:assembleDebug         # app/build/outputs/apk/debug/app-debug.apk
python -m scripts.android_vectors    # (repo root) rewrite the vectors after a Python change
python -m scripts.android_vectors --app-keys   # the public pack keys the app trusts
```

**Setup on this PC (2026-12-08):**
- **Android SDK** in `%LOCALAPPDATA%\Android\Sdk`: command-line tools, platform-tools, platform
  37.2, build-tools 37.0.0. `android/local.properties` points at it and is not committed.
- **Gradle download:** Java cannot reach `release-assets.githubusercontent.com` from this PC,
  although `curl` can. So the wrapper's Gradle zip was put in `~/.gradle/wrapper/dists` by hand;
  it was downloaded with curl and its SHA-256 checked. CI downloads it normally, and the
  wrapper pins the checksum.
- **sdkmanager names:** in Git Bash, sdkmanager takes `platforms/android-37.2`, not
  `platforms;android-37.2`, because the `.bat` splits on `;`.

## Modules

- **`core`:** plain Kotlin, runs on any JVM. These are the rules a phone applies.
  - **`Canonical`:** the bytes HazardLens signs, identical to `alerts.keys.canonical`. That
    means Python's key order, Python's float repr (`1e-05`, `1e+16`, `1.0`, `-0.0`), integers
    of any size, and Python's string escapes.
  - **`Signatures`:** Ed25519 through BouncyCastle, which works on every Android version.
  - **`RoutePack.check` / `unroll` / `routes`:** `models.route_pack.check` and `unroll`.
  - **`AlertPhone.check`:** `relay.device.Phone.check`, for Stage 37. It requires the alert
    schema with no extra fields, an alert key (never a pack key), no expiry, and a newer
    sequence; a cancel ends the alert.
  - **`PackStore`:** keeps one pack per region. A download replaces it only when it passes the
    check against the held sequence; a bad or old download never costs the phone its routes.
    The held pack is re-checked on load, so an expired one is reported, not used. Only `hzp-`
    keys are trusted.
  - **`Gateway`** (Stage 40): the signature the SMS gateway puts on its requests to the bridge,
    identical to `delivery/gateway.py` (HMAC-SHA256; vectors under `gateway`).
- **`app`:** one Compose screen.
  - **Stage 40:** opt-in check-ins (consent box, optional backup number), a receipt for every
    alert shown, "I am safe" / "I need help" on the alarm screen and under each alert
    (`CheckIn.kt`, `docs/status.md`).
  - **Inputs:** an API address (debug default `http://10.0.2.2:8010`, the emulator's view of
    the PC) and a region.
  - **Buttons:** Download pack, Show held.
  - **Routes:** a cell id and profile chips list its routes. Least exposed places are always
    labelled "NOT safe by the rule".
  - **Network:** plain http is allowed in debug builds only (`src/debug/AndroidManifest.xml`).
- **`gateway`** (Stage 40): a small app for phone B, the SMS gateway. A foreground service asks
  the SMS bridge for queued texts every 15 s and sends them from the SIM (at most 95 a day on
  the phone, 80 on the server); received texts go to the bridge. Plain Android views, `core`
  without H3. Paired over USB with `python -m delivery.gateway --pair SERIAL`; the bridge is
  reached at `127.0.0.1:8030` through `adb reverse`, the only plain-http address it allows.

## Cross-language vectors

`scripts/android_vectors.py` writes `android/core/src/test/resources/vectors.json` from the Python
code itself:
- **Canonical bytes** for awkward numbers and strings.
- **Route packs and Python's verdicts:** genuine, repeat, old, expired, tampered, unknown key,
  signed with the alert key, wrong format, unknown version. The genuine pack is a real slice of
  the Mumbai pack.
- **A run of alert messages with the phone's verdicts,** in order. It includes an alert signed
  with the pack key, which is refused.
- **Whole route lines** rebuilt from fragments.

Both sides test against the file: the Kotlin `VectorsTest` and the Python
`tests/test_android_vectors.py`. If Python changes, rewrite the vectors, and the Kotlin tests show
whether the app still agrees.

The vector keys come from a public seed and are **test-only**: they are in neither
`alert_keys` nor `pack_keys`, and a Python test checks that.

## CI

`.github/workflows/android.yml` runs `:core:test`, `:app:assembleDebug` and `:gateway:assembleDebug` on every push that
touches `android/`, and keeps the APK as an artifact for 7 days. It needs no secrets; Firebase
comes with Stage 37.

## Not done yet

- **Phone checks:** the app is installed on both phones (2026-12-09); the checklists of Stages
  37-40 (`docs/alarm.md`, `targeting.md`, `escape_map.md`, `drills.md`) are still to run.
- **No release signing:** debug builds only.

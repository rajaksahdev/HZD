# Stage 38: Privacy-preserving cell targeting

Date: 2026-12-08 · Status: built and committed 2026-12-08; **BLOCKED** on a Firebase project
(NEEDS_FROM_ME item 6) and two phones (item 7), as Stage 37

## Plan accepted on 2026-12-08

- **Server:** it broadcasts each alert to the region's Firebase topic. TEST and live go to
  different topics.
- **Phone:** it computes its own H3 cell, reads its wards from a signed map in the route pack,
  and filters the alerts itself. The user chose "region broadcast + phone filter" over ward
  topics and over sending the cell to the server.
- **Unknown place:** it means every alert of the region counts.
- **Moving:** an alert the phone already shows keeps counting after a move.

## What was found while building

- **The pack can carry the map without a format change.** The Python and Kotlin checks verify
  the signature over the whole body and accept extra keys. So `areas` is signed with the rest,
  old packs still pass, and a redrawn map fails. Mumbai pack 2 is 100 KB (pack 1 was 97 KB) and
  maps all 659 route cells to the 24 wards.
- **The cells come from `cell_admin`.** It already had every res-8 cell's ward shares
  (Stage 26), so border cells are listed under each ward they overlap.
- **h3-java on Android.** The jar carries the Android C libraries as resources, which Android
  cannot load from a jar. The build copies the two ARM builds into `jniLibs`, drops every other
  OS's copy from the APK, and the app uses `H3Core.newSystemInstance()`. On the JVM, the core's
  tests load the library from the jar. Both agree with Python h3 on 60 points.

## What changed

- **Server:**
  - `relay/alarm.py`: the area filter and "elsewhere".
  - `models/route_pack.py`: `areas`, `area_layer`, `areas_of`; `build` reads `cell_admin`.
  - `delivery/channels.py`: topics and `send_topic`.
  - `delivery/send.py`: the `fcm_topic` broadcast per message, `regions_for`, `region_texts`.
- **Vectors:** `scripts/android_vectors.py` adds `cells` (60 points) and `areas` (six phone
  runs, plus the map of the pack slice). The pack slice carries its part of the map.
- **Core:** `Cells.kt` (h3-java 4.5.1); `RoutePack.areasOf`; `AlarmRule` and `AlertInbox` take
  areas. The new test is `AreasTest` (3), so Kotlin has 17 tests.
- **App:**
  - "Use my location", "Subscribe" (topic) and a region-wide "Check now" in `AlertsSection`;
  - `AlarmCenter.myAreas`; text in the phone's language from the broadcast;
  - location permissions (foreground only);
  - h3 `jniLibs`; the cell and region kept across restarts;
  - version 0.38.0.
- **Tests:**
  - `tests/test_targeting.py` (11);
  - `tests/test_delivery.py` gets a fake Firebase and expects the `fcm_topic` row;
  - `tests/test_alarm_pipeline.py` expects the topic message beside the direct one.
- **Data:** Mumbai route pack rebuilt (sequence 2).
- **Docs:** `docs/targeting.md`, `docs/alarm.md`, README, CLAUDE.md, ROADMAP rows 37 and 38.

## Checked

- **Python:** 719 passed and 2 skipped (Nepal, by design), so 721. Ruff is clean on every
  changed file.
- **Kotlin:** 17 tests pass. The debug APK builds (17.9 MB, with h3 for arm64-v8a and
  armeabi-v7a), and Android lint reports no errors.
- **Vectors:** six phone runs give the same action, message by message, in Python and Kotlin.
  For example, a phone in L sees a K-W alert as "elsewhere" three times. A phone that moves
  from K-W to L still gets the red update and the cancel. A phone that moves from L to K-W
  misses the orange but rings at red.

## Checked on phones

Not yet: this is BLOCKED on items 6 and 7. Follow the checklist in `docs/targeting.md`.

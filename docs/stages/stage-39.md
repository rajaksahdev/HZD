# Stage 39: Offline escape map

Date: 2026-12-08 · Status: built and committed 2026-12-08; **BLOCKED** on two phones
(NEEDS_FROM_ME item 7) for the walk test

## Plan accepted on 2026-12-08

- **Base map:** the user chose "our own signed map file" over MapLibre with offline tiles and
  over routes only. It is built from the OSM layers in the database, signed with the pack key,
  and drawn on a Compose Canvas.
- **Guidance:** the user chose "follow the line" over spoken turns and over a static map. That
  means a dot, an arrow, the distance and minutes left, the next turn, an off-route warning that
  routes again, and arrival.
- **Checking without phones:** the Kotlin core draws the same scenes to PNG on the PC, and the
  load time and memory are measured for the largest map.

## What was found while building

- **Simplification:** simplifying a whole merged road network as one geometry, with its
  topology kept, ran for more than 10 minutes. Simplifying each merged line on its own takes
  seconds, and all six maps build in 34 s.
- **Sizes:** at 5 m the maps are 0.5–3.5 MB. Nepal is the largest, with 1.17 million road points.
  At 3 m Nepal would be 4.2 MB; at 10 m, 2.7 MB.
- **Checks:** `models.route_pack.check` and Kotlin `RoutePack.check` now take the expected format.
  Maps reuse the whole check (key, signature, expiry, sequence), and each kind refuses the other
  by name.
- **Memory:** the Nepal map holds about 27 MB of heap once loaded, and loads in about 0.4 s on the
  PC.

## What changed

- **Server:**
  - `models/map_pack.py`;
  - `api/migrations/008_map_packs.sql`;
  - `GET /v1/regions/{name}/map-pack` and `/info` in `api/routes_view.py`, which share the file
    serving with route packs;
  - `models/route_pack.check(..., fmt)`.
- **Guidance:** `relay/escape.py`.
- **Vectors:** `scripts/android_vectors.py` adds `maps` (8 check cases on a slice of the
  Mumbai map), `escape` (3 routes × 23 positions) and `escape_rules`.
- **Core:**
  - `Escape.kt` and `EscapeMap.kt` (load, layers by zoom, scene);
  - `RoutePack.check(..., format)`, and `PackStore` with a format;
  - tests in `EscapeTest` (6), so Kotlin has 23 tests;
  - the core runs its tests headless.
- **App:**
  - `EscapeActivity` (map, GPS, compass, guidance);
  - "Download map" and "Escape map" on the main screen;
  - "Show the way" on the alarm screen.
- **Data:** maps built for all six regions (sequence 1).
- **Tests:** `tests/test_escape_map.py` (10).
- **Docs:** `docs/escape_map.md`, `docs/android.md`, README, CLAUDE.md, ROADMAP rows 38
  (8738721) and 39.

## Checked

- **Python:** 729 passed and 2 skipped (Nepal, by design), so 731. Ruff is clean.
- **Kotlin:** 23 tests pass. The debug APK builds (18.0 MB), and Android lint reports no errors.
- **Pictures:** the Mumbai, Nepal and Sikkim scenes were drawn to PNG and looked at. Mumbai's
  street view shows the route along the sea front to a hospital, over major roads, streets,
  coastline and ward lines. The overview hides minor roads, as the zoom rule says.
- **Real maps:** the Nepal and Sikkim maps pass the Kotlin check with the app's own pack key.

## Checked on phones

Not yet: this is BLOCKED on item 7. Follow the walk test in `docs/escape_map.md`.

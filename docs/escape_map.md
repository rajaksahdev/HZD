# Offline escape map (Stage 39)

When an alert rings, the app can show the way to safety with no network. It draws the streets
around the person and the route from their cell to a safe place, then guides them along it.
- **A you-are-here dot** from the phone's own GPS.
- **An arrow** toward the route a little ahead, turned by the compass.
- **Distance and minutes left**, and the next turn.
- **A warning when they leave the route**, with a button to route again from where they are.
- **Arrival**, when they reach the safe place.

Nothing is sent anywhere: the position, the cell and the route stay on the phone.

**Status: built and tested, BLOCKED** on phones (NEEDS_FROM_ME item 7) for the walk test below.
The map, the check, the guidance and the drawing are tested on the PC against Python.

## Decisions (2026-12-08)

- **Our own signed map file, not map tiles.** It is built from the OpenStreetMap layers already
  in the database (Stage 27b) and drawn by the app on a Compose Canvas. It needs no map library,
  no tile server and no tile build tools, and it fits a 2 GB phone.
- **"Follow the line" guidance:** a dot, an arrow, metres and minutes left, the next turn, an
  off-route warning and arrival. There is no voice.
- **Same trust as the route packs.** The map is signed with the pack key (`hzp-`), never the
  alert key, and checked by the same code with its own format name. A map is never taken for a
  route pack, and a route pack never for a map.

## The map file (`models/map_pack.py`)

```bash
python -m models.map_pack --all          # build, sign and register every region's map
python -m models.map_pack --check data/processed/map_packs/mumbai_1.json.gz
GET /v1/regions/{name}/map-pack          # the latest signed map (gzip JSON), X-Pack-Sha256
GET /v1/regions/{name}/map-pack/info
```

| Field | What |
|---|---|
| `roads` | `major` (motorway to secondary, as landmarks), `minor` (tertiary, residential, service...), `path` (footway, steps, track...). Lines of one class are merged where they meet, simplified to 5 m, and stored as encoded polylines (about 1 m) |
| `water` | Coastline, rivers, streams, canals and drains, as lines |
| `areas` | `[id, name, [outline lines]]` of the pack's area layer (Mumbai wards, hill districts) |
| `bbox`, `simplify_m`, `note` | The note carries the OpenStreetMap attribution that the ODbL asks for. The app shows it on the map |
| `sequence`, `created_at`, `expires_at` | Expires after 180 days, because roads change slowly. A phone takes only a newer sequence |
| `key_id`, `signature` | Ed25519 with the pack key, over the canonical JSON of everything else |

Built on 2026-12-08:

| Region | File | Road lines (major / minor / path) | Road points |
|---|---|---|---|
| mumbai | 1.0 MB | 5,073 / 71,586 / 7,571 | 299,538 |
| nepal_bagmati | 3.5 MB | 615 / 39,920 / 61,644 | 1,170,985 |
| himachal_kullu_mandi | 1.1 MB | 269 / 5,053 / 3,763 | 378,725 |
| wayanad | 0.9 MB | 479 / 20,774 / 2,652 | 234,323 |
| uttarakhand_alaknanda | 0.7 MB | 55 / 1,437 / 1,725 | 221,024 |
| sikkim | 0.5 MB | 60 / 3,734 / 3,074 | 157,480 |

## Guidance (`relay/escape.py`, mirrored by `Escape.kt`)

All of it is in local metres around the route's start.
- **Where on the route:** the nearest point on the route.
- **Left:** distance left along the route, and minutes left in proportion to the route's own
  walking time, so slopes count as they did when the route was built.
- **The arrow:** it points at the route `AHEAD_M` = 30 m past the nearest point, so it leads
  back onto the route rather than straight to the end.
- **The next turn:** the next change of direction of at least 35°, left or right.
- **State:** `arrived` within 25 m of the end; `off_route` beyond 40 m from the line (city GPS
  is often 10–30 m off); otherwise `on_route`.
- **Routing again:** off the route, "Route from where I am now" takes the cell of the current
  position and that cell's route in the held pack.

## The app

- **Main screen:**
  - "Download map" fetches the region's map and keeps it only if it passes the check; a refused
    map leaves the held one in place.
  - "Escape map" opens the map for the chosen profile.
- **Alarm screen:** "Show the way" acknowledges the alarm and opens the map over the lock screen,
  with the flood or landslide profile from the signed alert.
- **Map screen:**
  - **Drawing:** TEST banner; destination and kind (a least-exposed place is labelled "NOT safe
    by the rule"); arrow and guidance; profile chips; "Follow me"; pan and pinch zoom.
  - **Zoom:** paths show from 4 m per pixel, minor roads from 12 m.
  - **Missing map:** if no map is held, the route is still drawn, on a blank background, with a
    note to download the map.

## Tests

- **Python** (`tests/test_escape_map.py`, 10):
  - road classes; merging, simplifying and stable output;
  - signing and checks: tamper, expiry, a map offered as a route pack and the other way round,
    the alert key;
  - every built map passes, is under 5 MB and matches its row;
  - the API serves the same bytes;
  - guidance on an L-shaped route; the projection round trip;
  - the vectors;
  - source checks on the screen: no network, checked files only, OSM attribution.
- **Kotlin** (`EscapeTest`, 6):
  - the map-check vectors;
  - the map loads every line;
  - the guidance matches Python to within 1e-6 m at 69 positions on 3 routes;
  - the scene keeps to what the zoom and view allow;
  - the PNG renders;
  - an opt-in test on a real map file.
- **The opt-in test:** `HZ_MAP_PACK=<path> ./gradlew :core:test` checks a real map with the app's
  own pack keys and writes the load time and memory to `android/core/build/scenes/`. It also
  draws an overview and a street view of that map there.

Measured on this PC (JVM):

| Region | Parse | Check | Load | Heap held |
|---|---|---|---|---|
| nepal_bagmati | 101 ms | 115 ms | 202 ms | 27 MB |
| sikkim | 18 ms | 52 ms | 67 ms | 3 MB |

A slow phone may be 5–10 times slower: a few seconds for Nepal. The app loads the map off the main
thread.

## Walk test on phones (BLOCKED: item 7)

1. Run `python -m models.route_pack --all` and `python -m models.map_pack --all`. On the phone,
   download the pack and the map for Mumbai.
2. Allow location. Stand outdoors and open "Escape map". The dot should be within about 20 m of
   where you are, and the route should start from your cell.
3. Walk 200 m along the route. The metres left should fall by about 200, the minutes left by
   about the same share, and the arrow should point along the street.
4. Step 60 m off the route. "You are … from the route" should appear. Press "Route from where I
   am now": a new route should be drawn from the new cell.
5. Walk to the end: "You have arrived".
6. Flight mode on, then repeat steps 2–3: everything should still work.
7. On the 2 GB phone, open the Nepal map. Note the load time, check that pan and zoom stay smooth,
   and note the app's memory (Android Studio profiler or `adb shell dumpsys meminfo
   org.hazardlens.app`).
8. From a red TEST alarm, press "Show the way" while the phone is locked. The map should show over
   the lock screen.
9. Note the results in `docs/stages/stage-39.md` under "Checked on phones".

## Limits

- **No labels:** the map shows no street names, only the destination's name.
- **Water is drawn as lines:** coastline and rivers, but the sea is not filled.
- **Strokes are rebuilt for every frame.** This is fine for the views measured on the PC, but
  untested on a slow phone (step 7).
- **Compass:** the arrow uses the rotation-vector sensor. A phone without one shows the arrow
  north-up.
- **Position only while the screen is open:** it uses no background location.
- **OSM data** is from Geofabrik extracts of 2–7 December 2026 (Stage 27b). OSM coverage is thin
  in Sikkim and in parts of the hills.

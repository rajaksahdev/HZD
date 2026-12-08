# Stage 35: Hazard-aware routing and signed route packs

Date: 2026-12-08 · Status: done, committed 2026-12-08

Plan accepted on 2026-12-08:
1. fixed profiles per hazard (`none`, `flood`, `landslide`), built ahead of time;
2. road flags: flood = HAND < 3 m or a glacial-lake corridor; landslide = slope ≥ 25° or
   ≥ 25° ground above within 100 m; flagged road avoided where any other way exists;
3. route packs signed with a separate pack key, valid 30 days.

## What was found while building

- **False cliffs.** The first run gave mountain walking speeds near 0.1 km/h. Short road pieces
  read the 30 m DEM pixel by pixel, so 2 m of road could "climb" 10 m. Fixed:
  - heights are interpolated between pixel centres;
  - each grade is measured over at least 30 m.

  Sikkim's median speed is now 3.7 km/h. A test guards the fix.
- **Packs too big for a phone.** Every route was stored whole, so Uttarakhand's pack was 57 MB
  (thousands of cells walking to one far shelter). Routes of one search now share their ends:
  a fragment runs until it meets an earlier route, then points into it (`route_fragments`).
  Uttarakhand's pack is now 1.0 MB, and phones rebuild every line exactly (tested against the
  stored lines).
- **Least-exposed routes that went further** than the safe shelter added nothing; one is now
  kept only when it is quicker.
- **The migration runner** passes SQL through psycopg, which treats `%` as a placeholder, so the
  key-prefix check uses `left(key_id, 4)` instead of `LIKE 'hzp-%'`.

## What changed

- `models/routing.py`: the network, flags, Tobler walking time, multi-source Dijkstra (scipy)
  per profile and destination, stored in `cell_routes`.
- `models/route_pack.py`: pack body, encoded polylines, signing, `check`, gzip with fixed bytes,
  `route_packs` rows.
- `alerts/pack_keys.py`: the pack key (`hzp-`), refusing the alert key; `pack_keys` table.
- `api/migrations/007_routes.sql`: `pack_keys`, `cell_routes`, `route_fragments`, `route_packs`.
- `api/routes_view.py`, mounted in `api/main.py`: four read-only GET routes; imports nothing
  from `alerts`.
- `.env.example`: `PACK_SIGNING_KEY_PATH`.
- `tests/test_routing.py`: 25 tests. They cover detours, crossings with metres, uphill time,
  short-piece grades, the polyline example, the pack checks, and both wrong-key cases (a pack
  signed with the alert key, an alert signed with the pack key).
- Docs: `docs/routing.md`, README, CLAUDE.md, ROADMAP row 35.

## Results

See `docs/routing.md` for the full table. Packs: Mumbai 97 KB, Wayanad 362 KB, Nepal 2.3 MB, Kullu + Mandi 1.5 MB, Sikkim 0.5 MB, Uttarakhand 1.0 MB; all six pass `--check`. Mumbai: 93% of people within 30 minutes of a safe shelter (80% on the flood profile). Himalayan packs: 0–7% within 30 minutes; least exposed places bring 2–21% within an hour.

## Not done / limits

- **Fixed profiles,** not the day's risk. Capacity is not shared out between shelters.
- **In the hills** the routes show how few safe places OSM has. The routes there are the
  least-exposed ones, and Stage 34's official lists would change them most.
- **Nothing on a phone yet:** Stage 36 builds the app, Stage 39 the offline map.

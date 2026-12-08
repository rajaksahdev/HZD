# Stage 34: Safe places

Date: 2026-12-08 · Status: done, committed 2026-12-08

Plan accepted on 2026-12-08:
1. capacity = OSM floor area / 3.5 m² (Sphere), unknown where no building is mapped;
2. flood-safe = HAND ≥ 5 m and outside every glacial-lake corridor (32b);
3. landslide-safe = slope < 15° and nothing ≥ 25° within 200 m uphill;
4. reachable = a road within 250 m;
5. hospitals listed with their own checks but not counted as shelters;
6. official lists: CSV import, optional (NEEDS_FROM_ME item 12).

Added during the build (asked and accepted the same day): a **least exposed** tier for the hills.

## What was found while building

- **The strict landslide rule leaves the Himalayan packs almost empty.** Sikkim 1 safe of 60
  candidates, Uttarakhand 1 of 43, Kullu + Mandi 38 of 478. Nearly every place has 25° ground
  above it within 200 m. Routing (35) would have nowhere to send people.
- **Accepted fix:** keep "safe" strict. Where a cell has no safe shelter within 2 km, also store
  the 3 least exposed of its 10 nearest candidates that pass the flood and road checks, ranked by
  exposure = max(slope / 15, steepest higher ground / 25). The API labels them "not safe by the
  rule" every time.

## What changed

- `pipelines/sources/osm_buildings.py`, source `osm_buildings`: floor area under each candidate
  from the cached Geofabrik files (footprint × `building:levels`), to
  `data/processed/osm/<pack>_place_buildings.json`.
- `api/migrations/006_safe_places.sql`: `safe_places` (checks, reasons, capacity, load) and
  `cell_safe_places` (shelter ranks 1–3, hospital, fallback ranks 1–3 per res-8 cell).
- `models/safe_places.py`: the checks, nearest per cell (BallTree, great circle), people load,
  gaps, official CSV reader, lake-corridor cache in `data/processed/upstream/`.
- `api/safe_places_view.py`, mounted in `api/main.py`: three read-only GET routes.
- `tests/test_safe_places.py`: 27 tests.
- Docs: `docs/safe_places.md`, README section, CLAUDE.md, ROADMAP row 34, NEEDS_FROM_ME item 12.

## Results

See the table in `docs/safe_places.md`. In short: Mumbai 522 safe of 920 (known capacity about
211,000 for 13.2 M people); Wayanad 712 of 1,070; Nepal Bagmati 1,882 of 6,853; the Himalayan
packs depend on the least exposed tier.

## Not done / limits

- Official lists not supplied (optional).
- Straight-line distance only; road routing is Stage 35.

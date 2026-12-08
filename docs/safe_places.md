# Safe places (Stage 34)

Where could the people of each cell go, and why does a place count as safe? This stage checks
every candidate in every pack against the terrain and lists the nearest ones for each res-8 cell.
It is the input for hazard-aware routing (Stage 35).

```bash
docker compose up -d db
python -m pipelines.ingest --region mumbai --source osm_buildings   # floor area (33 s to 3 min)
python -m models.safe_places --pack mumbai     # or --all; --show mumbai for the busiest places
uvicorn api.main:app --port 8010
curl "localhost:8010/v1/regions/mumbai/safe-places?safe=true"
curl "localhost:8010/v1/regions/mumbai/safe-places/gaps"
curl "localhost:8010/v1/regions/sikkim/cells/<cell_id>/safe-places"
```

**Not an official shelter list.** These are OpenStreetMap candidates checked against terrain,
for operators who know which buildings are actually open. Nothing here reaches the alert engine.

## Candidates

- **Shelters:** OSM schools, community halls, shelters and assembly points (Stage 27b).
- **Hospitals:** they get the same checks and are listed, but they **do not count as
  shelters**, because they need their space for patients (decided 2026-12-08).
- **Official lists:** none yet (NEEDS_FROM_ME item 12). Put a CSV at
  `data/raw/shelters/<pack>.csv` with columns `name,lat,lon` and an optional `capacity`. Its
  rows become places with source `official` the next time the pack is built.

## The checks (limits agreed on 2026-12-08)

Each check applies only to packs with that hazard (`hazards:` in `region.yaml`; heat is
ignored).

| Check | Packs | Passes when | Reason given when it fails |
|---|---|---|---|
| Flood | flood or glof | The place's 30 m pixel is at least 5 m above the nearest drainage (HAND, Stage 27b), and the place is outside every glacial-lake corridor (Stage 32b, lakes of 0.1 km² or more) | "low ground: 2.1 m above drainage", "below a glacial lake, inside its flood corridor" |
| Landslide | landslide | The slope at the place is under 15°, and no ground within 200 m that stands higher than the place is 25° or steeper | "on a slope of 18 degrees", "steep ground (>= 25 degrees) above it within 200 m" |
| Reachable | all | An OSM road is within 250 m | "no road within 250 m (410 m)" |

- **Safe** means every check passes.
- **Exposure** = max(slope / 15, steepest higher ground / 25). Under 1 passes both landslide
  checks; a lower value means less exposed.

## Capacity

- **Formula:** floor area ÷ 3.5 m² per person. That is the Sphere Handbook's covered space per
  person (2018, shelter standard 3).
- **Floor area:** `pipelines/sources/osm_buildings.py` reads the building footprints near each
  candidate from the Geofabrik file already held:
  - a place mapped as an area gets the buildings whose centre is inside it;
  - a place mapped as a point gets the building under it;
  - each footprint is multiplied by `building:levels` (1 when missing).
- **An upper bound:** corridors, walls and furniture take part of the floor.
- **Unknown, not zero,** when no building is mapped.

## Per cell

`cell_safe_places`, straight-line distance from the cell's centre (road distance is Stage 35):
- **shelter:** the 3 nearest safe shelters;
- **hospital:** the nearest safe hospital;
- **fallback ("least exposed", hills; accepted 2026-12-08):** for cells with no safe shelter
  within 2 km, the 3 least exposed of the 10 nearest candidates that pass the flood and road
  checks.
  - They are **not safe by the rule**, and the API says so with every one.
  - They exist because the Himalayan packs have almost no place without steep ground above it.

Everyone is counted at their cell's nearest safe shelter (`people_nearest`), to show where
capacity runs short.

## Results (2026-12-08)

| Pack | Shelter candidates | Safe | Safe with known capacity | Capacity (people) | Hospitals safe | Median km to a safe shelter | People > 2 km from one | Of those, with a least exposed place ≤ 2 km |
|---|---|---|---|---|---|---|---|---|
| Mumbai | 920 | 522 | 355 | 210,826 | 914 of 1,414 | 0.87 | 417,631 of 13.2 M | 0 |
| Wayanad | 1,070 | 712 | 407 | 155,768 | 283 of 395 | 1.64 | 76,259 of 0.80 M | 4,767 |
| Nepal Bagmati | 6,853 | 1,882 | 1,266 | 279,260 | 159 of 395 | 4.21 | 742,943 of 4.28 M | 352,399 |
| Kullu + Mandi | 478 | 38 | 11 | 7,495 | 48 of 141 | 18.2 | 1,352,250 of 1.51 M | 50,343 |
| Sikkim | 60 | 1 | 0 | 0 | 0 of 20 | 40.4 | 707,321 of 0.72 M | 52,591 |
| Uttarakhand | 43 | 1 | 0 | 0 | 4 of 43 | 78.6 | 691,720 of 0.69 M | 4,459 |

**What it shows**

- **Mumbai.** Most failures are low ground (343 of the 398 unsafe candidates). Known capacity
  is about 211,000 places for 13.2 million people: schools alone cannot hold a city. Operators
  need the official list.
- **The Himalayan packs.**
  - OSM has very few candidates there: 60 in all of Sikkim, 43 in Uttarakhand.
  - Almost all of them have steep ground above them.
  - So the strict rule leaves nearly everyone far from a safe place, and the least exposed
    places are the practical answer, clearly labelled.
- **Nepal Bagmati.** The flat Kathmandu valley floor holds most of the 1,882 safe places.

## Known limits

- **OSM coverage.** It is thin in the hills and missing for many government schools.
- **A point inside a big building gets all of it.** For example, a blood bank mapped inside a
  hospital block gets the whole block's floor area.
- **Straight lines, not roads.** Stage 35 routes on roads, around the hazard.
- **30 m terrain.** HAND and slope at 30 m miss embankments, retaining walls and building
  floors above flood level.
- **No open/closed status, no condition, no ownership.** Operators decide which buildings to
  open.

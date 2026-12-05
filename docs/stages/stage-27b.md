# Stage 27b: terrain, OpenStreetMap and population

Date: 2026-12-05 (built 2026-12-02 to 05) · Status: committed (see `docs/ROADMAP.md`)

Stage 27 is split in two: 27b (static layers: DEM, HAND, OSM, population) was built first;
27a (weather and river adapters, decisions in `docs/ROADMAP.md`) comes next.

## What changed

- `pipelines/ingest.py`: one command, `python -m pipelines.ingest --region <pack> --source
  copdem|terrain|osm|worldpop|all`, and `--check` (per-pack table).
- `pipelines/catalog.py` and the committed root `catalog.yaml`: every source with URL, licence,
  dates, variables and each file's SHA-256; `docs/data_log.md` gets a generated table.
- `pipelines/terrain.py`: fill, flow direction, accumulation, streams (1 km²), HAND with the
  sea as drainage on the coast, river lines (25 km²); a small `np.in1d` shim because pysheds
  0.5 still calls it and NumPy 2.4 removed it.
- `pipelines/sources/copdem.py` (whole-bbox DEM), `osm_geofabrik.py` (download, clip, load),
  `worldpop.py` (ranged read of the national file, people per cell).
- `pipelines/store.py`: `stream_raw` for large downloads (through a `.part` file, retries on
  429/5xx, never overwrites).
- `regions/`: `osm` and `hand` settings in `region.yaml`; `build.py` gains `cell_pixels`
  (shared by elevation, HAND and population), `pack_area`, `pack_cells`, `update_cells`.
- `api/migrations/002_terrain_osm_population.sql`: HAND and population columns on `cells`;
  tables `osm_roads`, `osm_pois`, `osm_water`. Additive.
- Data-adapter skill updated to the root `catalog.yaml` and `pipelines.ingest`; its evals
  rewritten to match, plus a new `worldcover-landcover` case.
- `requirements.txt` / lock: `pysheds==0.5`, `osmium==4.3.2` (and their dependencies).
- Docs: `docs/terrain.md`, README section, CLAUDE.md, ROADMAP (row 26 hash 4483c16).

## How to run

```bash
docker compose up -d db redis
python -m pipelines.ingest --region mumbai --source all
python -m pipelines.ingest --region uttarakhand_alaknanda --source all   # ~81 MB DEM, 353 MB OSM zone
python -m pipelines.ingest --check
```

## Tests

`tests/test_terrain_osm.py`, 34 tests:
- Offline, network blocked: HAND on a synthetic V valley (zero on the floor, height above it
  on the sides, empty border), missing pixels stay missing, sea mask, pixel area; rasters
  written and read back; 11 OSM tag cases; clip of a hand-written OSM file (road crossing the
  edge kept whole, outside road dropped, polygon school as a point inside it, bus shelter
  skipped); population sums with nodata, negative, NaN and outside-area pixels; catalogue
  update by path, problems, data-log table replaced not appended, committed catalogue complete;
  `stream_raw` retries 503/429 then saves, stops on 404, refuses to overwrite; CLI arguments.
- Data checks on both real packs: HAND for over 99% of land cells, hospitals and schools > 10,
  people > 100,000, no negative HAND or population, POIs near the bbox; migration 002 once.

Full suite: 355 passed (321 before + 34).

## Results

| Pack | Res-8 cells | No HAND | Roads | Hospitals | Schools | People |
|---|---|---|---|---|---|---|
| mumbai | 789 | 6 | 107,845 | 1,414 | 743 | 4,067,807 |
| uttarakhand_alaknanda | 12,751 | 9 | 6,566 | 43 | 17 | 691,720 |

Median cell HAND: Mumbai 5.7 m (120 cells under 2 m), Uttarakhand 310 m.

## Known limits

- **Mumbai population:** WorldPop constrained gives 4.07 M in the wards against 13.2 M from
  HRSL and 12.4 M in the 2011 Census. Open question for the user: HRSL or WorldPop
  unconstrained for Mumbai.
- HAND is from a surface model (buildings, trees): good for ranking cells, not for depths.
- Uttarakhand OSM is sparse (43 hospitals, 17 schools).
- Copernicus licence wording still to confirm.

## Next

Stage 27a: weather and river adapters (Open-Meteo at res 5, Single Runs, GloFAS blocked on
`EWDS_API_KEY`, missing IMD years), with the decisions recorded in `docs/ROADMAP.md`.

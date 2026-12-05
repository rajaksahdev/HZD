# Terrain, OpenStreetMap and population per cell (Stage 27b)

```bash
docker compose up -d db redis
python -m pipelines.ingest --region mumbai --source all            # copdem, terrain, osm, worldpop
python -m pipelines.ingest --region uttarakhand_alaknanda --source all
python -m pipelines.ingest --check                                 # the per-pack check below
```

Every download goes to `data/raw/` once, with its SHA-256 in `data/raw/manifest.jsonl`, and is
listed in the committed `catalog.yaml` (written by `pipelines/catalog.py`, never by hand). The
table at the end of `docs/data_log.md` is generated from it.

## Sources

| Source | Module | What is read |
|---|---|---|
| Copernicus DEM GLO-30 | `pipelines/sources/copdem.py` | the whole pack bbox (`data/raw/dem/copdem30_<pack>_bbox.tif`); Stage 26's file covers only the area window, HAND needs the full catchment |
| Geofabrik India zone extracts | `pipelines/sources/osm_geofabrik.py` | the zone named in `region.yaml` (`osm.geofabrik_zone`), clipped to the bbox with pyosmium |
| WorldPop R2025A, 2025, constrained, 100 m | `pipelines/sources/worldpop.py` | the pack bbox as a ranged HTTP read of the 778 MB national file |

## Terrain (`pipelines/terrain.py`)

pysheds 0.5, D8 routing: fill pits and depressions, resolve flats, flow direction, flow
accumulation. A stream starts where `hand.stream_km2` (1 km² in both packs) drains to a pixel.
HAND is a pixel's height above the stream pixel it drains to. On the coast, low pixels
(≤ 0.5 m) connected to the window's edge count as drainage, so HAND there is height above the
sea; inland low ground does not. Slope comes from the unfilled DEM.

Rasters in `data/processed/terrain/<pack>/`: `dem_filled`, `slope`, `flowdir`, `flowacc`,
`streams`, `hand` (`.tif`) and `rivers.geojson` (streams draining 25 km² or more).

Per cell (`cells`, migration `002`): `hand_mean_m`, `hand_min_m`, `hand_p10_m` and
`slope_mean_deg`, over the cell's pixels inside the pack's area.

## OpenStreetMap

Clip: every object with a wanted tag that touches the bbox; ways stay whole (a road crossing the
bbox edge is not cut). Tables:

- `osm_roads`: every `highway=*` line with its type.
- `osm_pois`: hospitals (`amenity` or `healthcare=hospital`), schools, community halls
  (`community_centre`), shelters (not bus stops or picnic shelters) and assembly points;
  polygons are stored as a point inside them.
- `osm_water`: rivers, streams, canals, drains, coastline.

Each run replaces the pack's rows.

## Population

People per cell = the sum of the 100 m pixels whose centre lies in the cell and inside the
pack's area. Nodata and negative pixels are dropped. `cells.population_source` names the
dataset.

## Results (2026-12-02)

| Pack | Res-8 cells | No HAND | Median cell HAND | Roads | Hospitals | Schools | Shelters | People |
|---|---|---|---|---|---|---|---|---|
| mumbai | 789 | 6 | 5.7 m | 107,845 | 1,414 | 743 | 100 (+73 halls, 4 assembly points) | 13,216,501 (HRSL; WorldPop gave 4,067,807) |
| uttarakhand_alaknanda | 12,751 | 9 | 310 m | 6,566 | 43 | 17 | 26 | 691,720 |

Water lines: Mumbai 116 rivers, 381 streams, 66 canals, 957 drains, 101 coastline pieces;
Uttarakhand 134 rivers, 1,960 streams. 120 Mumbai cells have a mean HAND under 2 m.

## Known limits

- **Mumbai uses HRSL, not WorldPop (Stage 27a).** WorldPop constrained gave 4.07 M people in
  the 24 wards; HRSL gives 13.2 M with the same code, and the 2011 Census counted 12.4 M.
  Constrained WorldPop only puts people on mapped buildings and undercounts dense, informal
  housing. Each pack names its dataset (`population:` in region.yaml); Uttarakhand keeps
  WorldPop. `pipelines/sources/hrsl.py`.
- **Surface model, not ground.** GLO-30 includes buildings and trees, so city HAND is noisy
  and flyovers can dam a flow path. Fine for ranking cells, not for depths.
- **Edges.** pysheds leaves the one-pixel border of the window without HAND; the window is the
  pack bbox, so this only touches cells at the bbox edge. 6 Mumbai and 9 Uttarakhand land
  cells have no HAND (under 1%, checked by `tests/test_terrain_osm.py`); the reason per cell
  was not looked at.
- **Uttarakhand OSM is thin:** 43 hospitals and 17 schools for two districts. The map is
  incomplete there, not the code.
- Hill HAND is large (median 310 m) because slopes are steep and 1 km² streams are about 1 km
  apart; it is not used for floods in the hills (Stage 32 uses the river network).
- Copernicus licence wording still to confirm (marked in `catalog.yaml`).

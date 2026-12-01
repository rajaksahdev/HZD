# Stage 26: India grid (H3) and region packs

Date: 2026-12-01 · Status: committed (see `docs/ROADMAP.md`)

## What changed

- `regions/`: region packs and their builder.
  - `regions/mumbai/region.yaml` (the 24 wards) and `regions/uttarakhand_alaknanda/region.yaml`
    (Chamoli + Rudraprayag), checked by a strict Pydantic model (`regions/__init__.py`).
  - `regions/build.py`: H3 res-8 cells touching the pack's area plus their res-7 parents,
    admin units, area shares per cell computed in PostGIS, elevation and slope statistics from
    Copernicus GLO-30.
  - `regions/boundaries.py`: DataMeet Census 2011 district shapes, saved with checksums.
- `api/migrations/001_regions_cells.sql`: tables `regions`, `cells`, `region_cells`,
  `admin_units`, `cell_admin`. `api/db.py:init_db()` now applies new SQL migrations once,
  recorded in `schema_migrations`, under an advisory lock. No existing table changed.
- Small change from the plan: `admin_units` and `cell_admin` are keyed by pack as well, so a
  unit belongs to one pack and the DB tests can build their own pack without touching
  `mumbai`. No SQLAlchemy models for the new tables: the SQL file is the one definition.
- `requirements.txt` / lock: `h3==4.5.1`, `pyyaml` (already installed through MLflow).
- Docs: `docs/regions.md`, README section, CLAUDE.md, ROADMAP (with the 27a decisions),
  NEEDS_FROM_ME (LGD codes), data log (DataMeet row; DEM row extended).

## How to run

```bash
docker compose up -d db redis
python -m regions.build --region mumbai
python -m regions.build --region uttarakhand_alaknanda   # 68 MB DEM window, once
python -m regions.build --list
```

## Tests

`tests/test_regions.py`, 28 tests:
- 20 offline, network blocked: pack loading and 6 kinds of bad pack refused; a point's cell
  contains it; covers have no gaps; parents; slope of planes at 5, 15 and 30° within 0.5°;
  exact zonal statistics; mask and missing values; DEM tiles.
- 8 on the database, building a separate `pytest_mumbai` pack (removed afterwards): every ward
  has cells; ward shares of inland cells add up to 1; one primary ward per cell; each ward's
  area rebuilt from cells within 2%; points 1 km inside a ward get it as primary; res-8
  parents belong to the pack; the migration runs once.

Full suite: 321 passed (293 before + 28).

## Results

| Pack | Res-8 | Res-7 | Land | Download |
|---|---|---|---|---|
| mumbai | 789 | 137 | 459 km² | DataMeet districts 9.9 MB (shared); DEM already on disk |
| uttarakhand_alaknanda | 12,751 | 1,910 | 9,685 km² | DEM window 68 MB |

Uttarakhand elevation 594–7,804 m, mean slope 31°; Mumbai 0–488 m, mean slope 5°.

## Known limits

- H3 cells don't nest exactly; HazardLens defines a point's res-7 cell as the parent of its
  res-8 cell (found by a failing test while building this stage).
- LGD codes: none verified (captcha on the LGD site). Mumbai 482/483 inferred from SACHET;
  Uttarakhand has Census 2011 codes only; no state LGD code. NEEDS_FROM_ME item 13.
- District shapes are Census 2011; Chamoli's international border follows that file.
- Elevation is a surface model (buildings and trees). 5 Mumbai res-8 cells have no elevation
  and 11 Mumbai cells no district (shore slivers).
- Cell-keyed risk and alerts are moved to Stages 29, 31 and 38.

## Next

Stage 27 (27a): weather and river adapters, with the decisions recorded in `docs/ROADMAP.md`.

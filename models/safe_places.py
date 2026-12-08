"""Safe places (Stage 34): where people in each cell could go, and why a place counts as safe.

python -m models.safe_places --pack mumbai        check every candidate, nearest per cell, store
python -m models.safe_places --all
python -m models.safe_places --show sikkim        counts, gaps and the busiest places

**Candidates.** OSM schools, community halls, shelters and assembly points (Stage 27b), plus an
official list when one is supplied as data/raw/shelters/<pack>.csv (name, lat, lon and an
optional capacity; NEEDS_FROM_ME item 12). Hospitals get the same checks and are listed, but are
not counted as shelters: they need their space for patients.

**Checks, with the reason for every failure** (decided 2026-12-08):
- **flood** (packs with flood or glof): the height above the nearest drainage (HAND, Stage 27b,
  at the place's own 30 m pixel) is at least HAND_MIN_M, and the place is outside every
  glacial-lake corridor (Stage 32b: lakes of 0.1 km2 or more);
- **landslide** (packs with landslide): the slope at the place is under SLOPE_MAX_DEG, and no
  ground within UPHILL_M that stands higher than the place is STEEP_DEG or steeper;
- **reachable**: an OSM road within ROAD_M.
A place is safe when it passes every check its pack's hazards call for and is reachable.

**Capacity.** Floor area of its buildings (pipelines/sources/osm_buildings.py) divided by
M2_PER_PERSON, the Sphere standard's 3.5 m2 of covered space per person. It is an upper bound:
corridors, walls and furniture take part of the floor. Unknown when no building was found.

**Per res-8 cell.** The NEAREST safe shelters and the nearest safe hospital in a straight line
from the cell's centre (road distance is Stage 35). Every person is counted at their cell's
nearest safe shelter (`people_nearest`), to show where capacity runs short. A cell with people
and no safe shelter within GAP_KM is a gap.

**Least exposed (hills; accepted 2026-12-08).** In the Himalayan packs almost every candidate has
steep ground above it, so few pass. For a cell with no safe shelter within GAP_KM, the
`fallback` rows give the NEAREST least exposed of its FALLBACK_POOL nearest candidates that pass
the flood and road checks, ranked by `exposure` (slope / 15, steepest higher ground / 25: the
larger). They are **not safe by the rule** and are always labelled so.

Not an official shelter list and not an instruction to go anywhere: decision support for
operators, who know which buildings are open. Nothing here reaches the alert engine.
"""

import argparse
import csv
import json
import math
import sys
from pathlib import Path

import h3
import numpy as np
import pandas as pd
from sqlalchemy import text

import regions
from api.config import settings

HAND_MIN_M = 5.0
SLOPE_MAX_DEG = 15.0
STEEP_DEG = 25.0  # the Stage 29 "steep" class
UPHILL_M = 200.0
ROAD_M = 250.0
ROAD_SEARCH_M = 1000.0
M2_PER_PERSON = 3.5  # Sphere Handbook (2018), shelter standard 3: 3.5 m2 covered space a person
NEAREST = 3
GAP_KM = 2.0
FALLBACK_POOL = 10  # where no safe shelter is near: the least exposed of the 10 nearest
CELL_RES = 8
M_PER_DEG = 111_320.0
EARTH_KM = 6371.0
SHELTER_CATEGORIES = ("school", "community_hall", "shelter", "assembly_point")
OFFICIAL_DIR = settings.raw_dir / "shelters"


# --- Terrain checks (pure) ----------------------------------------------------------------------


def pixel(transform, lat: float, lon: float) -> tuple[int, int]:
    return (
        int(math.floor((lat - transform.f) / transform.e)),
        int(math.floor((lon - transform.c) / transform.a)),
    )


def value_at(raster: np.ndarray, transform, lat: float, lon: float) -> float:
    r, c = pixel(transform, lat, lon)
    if not (0 <= r < raster.shape[0] and 0 <= c < raster.shape[1]):
        return float("nan")
    v = float(raster[r, c])
    return v if math.isfinite(v) else float("nan")


def uphill_max(dem, slope, transform, lat: float, lon: float, radius_m: float = UPHILL_M):
    """The steepest slope (degrees) of ground within radius_m that stands higher than the
    place: 0 when none is higher, None outside the terrain."""
    r, c = pixel(transform, lat, lon)
    if not (0 <= r < dem.shape[0] and 0 <= c < dem.shape[1]) or not np.isfinite(dem[r, c]):
        return None
    dy = abs(transform.e) * M_PER_DEG
    dx = abs(transform.a) * M_PER_DEG * math.cos(math.radians(lat))
    nr, nc = int(math.ceil(radius_m / dy)), int(math.ceil(radius_m / dx))
    r0, r1 = max(r - nr, 0), min(r + nr + 1, dem.shape[0])
    c0, c1 = max(c - nc, 0), min(c + nc + 1, dem.shape[1])
    yy, xx = np.mgrid[r0:r1, c0:c1]
    near = ((yy - r) * dy) ** 2 + ((xx - c) * dx) ** 2 <= radius_m**2
    higher = near & (dem[r0:r1, c0:c1] > dem[r, c])
    vals = slope[r0:r1, c0:c1][higher]
    vals = vals[np.isfinite(vals)]
    return float(vals.max()) if vals.size else 0.0


def steep_uphill(dem, slope, transform, lat: float, lon: float, radius_m: float = UPHILL_M):
    """True when ground within radius_m that stands higher than the place is STEEP_DEG or
    steeper; None outside the terrain."""
    m = uphill_max(dem, slope, transform, lat, lon, radius_m)
    return None if m is None else m >= STEEP_DEG


def exposure(slope_deg, uphill_max_deg) -> float:
    """Landslide exposure of a place: the larger of its slope over SLOPE_MAX_DEG and the
    steepest higher ground near it over STEEP_DEG. Under 1 passes both landslide checks; lower
    is less exposed. NaN when either is unknown (pure)."""
    a = float("nan") if slope_deg is None else float(slope_deg)
    b = float("nan") if uphill_max_deg is None else float(uphill_max_deg)
    if not (math.isfinite(a) and math.isfinite(b)):
        return float("nan")
    return max(a / SLOPE_MAX_DEG, b / STEEP_DEG)


def judge(p: dict, hazards: set[str]) -> dict:
    """flood_safe, landslide_safe, reachable, safe and the reasons for each failure (pure).
    `p` has hand_m, slope_deg, steep_uphill, road_m, in_lake_corridor."""
    reasons = []
    flood_ok = True
    if hazards & {"flood", "glof"}:
        hand = p.get("hand_m")
        if hand is None or not math.isfinite(hand):
            flood_ok = False
            reasons.append("no height above drainage (HAND) at the place")
        elif hand < HAND_MIN_M:
            flood_ok = False
            reasons.append(f"low ground: {hand:.1f} m above drainage (< {HAND_MIN_M:g} m)")
        if p.get("in_lake_corridor"):
            flood_ok = False
            reasons.append("below a glacial lake, inside its flood corridor")
    slide_ok = True
    if "landslide" in hazards:
        slope = p.get("slope_deg")
        if slope is None or not math.isfinite(slope):
            slide_ok = False
            reasons.append("no slope at the place")
        elif slope >= SLOPE_MAX_DEG:
            slide_ok = False
            reasons.append(f"on a slope of {slope:.0f} degrees (>= {SLOPE_MAX_DEG:g})")
        if p.get("steep_uphill"):
            slide_ok = False
            reasons.append(
                f"steep ground (>= {STEEP_DEG:g} degrees) above it within {UPHILL_M:g} m"
            )
    road = p.get("road_m")
    reach = road is not None and math.isfinite(road) and road <= ROAD_M
    if not reach:
        far = "none within 1 km" if road is None or not math.isfinite(road) else f"{road:.0f} m"
        reasons.append(f"no road within {ROAD_M:g} m ({far})")
    return {
        "flood_safe": flood_ok,
        "landslide_safe": slide_ok,
        "reachable": reach,
        "safe": flood_ok and slide_ok and reach,
        "reasons": reasons,
    }


def capacity(floor_m2) -> int | None:
    if floor_m2 is None or not math.isfinite(floor_m2) or floor_m2 <= 0:
        return None
    return int(floor_m2 // M2_PER_PERSON)


# --- Nearest places per cell (pure) -------------------------------------------------------------


def nearest(cells: pd.DataFrame, places: pd.DataFrame, k: int) -> pd.DataFrame:
    """For every cell (cell_id, lat, lon): the k nearest places (place_id, lat, lon) as rows
    cell_id, rank, place_id, km (great circle)."""
    from sklearn.neighbors import BallTree

    if places.empty or cells.empty:
        return pd.DataFrame(columns=["cell_id", "rank", "place_id", "km"])
    tree = BallTree(np.radians(places[["lat", "lon"]].to_numpy(float)), metric="haversine")
    k = min(k, len(places))
    dist, idx = tree.query(np.radians(cells[["lat", "lon"]].to_numpy(float)), k=k)
    ids = places["place_id"].to_numpy()
    rows = []
    for cell, d, i in zip(cells["cell_id"], dist, idx, strict=True):
        for rank, (dd, ii) in enumerate(zip(d, i, strict=True), start=1):
            rows.append({"cell_id": cell, "rank": rank, "place_id": ids[ii],
                         "km": round(float(dd) * EARTH_KM, 3)})  # fmt: skip
    return pd.DataFrame(rows)


def load_on_nearest(near: pd.DataFrame, people: dict[str, float]) -> dict[str, float]:
    """People of every cell counted at its nearest place (rank 1) (pure)."""
    out: dict[str, float] = {}
    for r in near[near["rank"] == 1].itertuples():
        out[r.place_id] = out.get(r.place_id, 0.0) + float(people.get(r.cell_id, 0.0))
    return out


def fallback(cells: pd.DataFrame, pool: pd.DataFrame, k: int = NEAREST) -> pd.DataFrame:
    """For cells with no safe shelter near: of the FALLBACK_POOL nearest places in `pool`
    (passing the flood and road checks), the k least exposed, ranked by exposure then
    distance (pure). Rows cell_id, rank, place_id, km."""
    if cells.empty or pool.empty:
        return pd.DataFrame(columns=["cell_id", "rank", "place_id", "km"])
    cand = nearest(cells, pool, FALLBACK_POOL)
    expo = dict(zip(pool["place_id"], pool["exposure"], strict=True))
    cand["exposure"] = cand["place_id"].map(expo).fillna(np.inf)
    cand = cand.sort_values(["cell_id", "exposure", "km"], kind="stable")
    cand = cand.groupby("cell_id", sort=False).head(k).copy()
    cand["rank"] = cand.groupby("cell_id", sort=False).cumcount() + 1
    return cand[["cell_id", "rank", "place_id", "km"]].reset_index(drop=True)


# --- Inputs ---------------------------------------------------------------------------------------


def read_rasters(pack: str) -> dict:
    import rasterio

    out = {}
    folder = settings.processed_dir / "terrain" / pack
    for name in ("hand", "slope", "dem_filled"):
        with rasterio.open(folder / f"{name}.tif") as src:
            a = src.read(1).astype("float64")
            if src.nodata is not None:
                a[a == src.nodata] = np.nan
            out[name] = a
            out["transform"] = src.transform
    return out


def read_official(pack: str, folder: Path = OFFICIAL_DIR) -> list[dict]:
    """Rows of data/raw/shelters/<pack>.csv (name, lat, lon, capacity optional); [] without."""
    path = folder / f"{pack}.csv"
    if not path.exists():
        return []
    out = []
    with path.open(encoding="utf-8-sig", newline="") as f:
        for i, row in enumerate(csv.DictReader(f), start=1):
            lat, lon = float(row["lat"]), float(row["lon"])
            cap = row.get("capacity") or ""
            out.append({"place_id": f"official:{i}", "source": "official", "category": "shelter",
                        "name": row.get("name") or None, "lat": lat, "lon": lon,
                        "capacity_given": int(float(cap)) if cap.strip() else None})  # fmt: skip
    return out


def corridor_cells(pack) -> set[str]:
    """res-8 cells inside the corridor of any Hi-MAG lake of 0.1 km2 or more (Stage 32b),
    cached in data/processed/upstream/<pack>_corridor_cells.json."""
    if "himag" not in pack.sources:
        return set()
    from models import upstream

    path = settings.processed_dir / "upstream" / f"{pack.name}_corridor_cells.json"
    if path.exists():
        return set(json.loads(path.read_text(encoding="utf-8"))["cells"])
    t = upstream.read_terrain(pack.name)
    table = upstream.lakes(pack.name)
    cells: set[str] = set()
    for gl_id in table.loc[table["area_m2"] >= upstream.MIN_LAKE_M2, "gl_id"]:
        r = upstream.countdown(pack.name, lake=gl_id, terrain=t, people={})
        cells |= {c["cell_id"] for c in r["cells"]}
    path.parent.mkdir(parents=True, exist_ok=True)
    body = {"lakes_min_m2": upstream.MIN_LAKE_M2, "cells": sorted(cells)}
    path.write_text(json.dumps(body), encoding="utf-8")
    return cells


def candidates(conn, pack) -> list[dict]:
    from pipelines.sources import osm_buildings

    rows = conn.execute(
        text(
            "SELECT osm_type, osm_id, category, name, ST_Y(geometry), ST_X(geometry) "
            "FROM osm_pois WHERE region_id = :r"
        ),
        {"r": pack.name},
    ).fetchall()
    path = osm_buildings.out_path(pack.name)
    floors = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    out = []
    for t, i, cat, name, lat, lon in rows:
        k = osm_buildings.key(t.strip(), i)
        out.append({"place_id": f"osm:{k}", "source": "osm", "category": cat, "name": name,
                    "lat": lat, "lon": lon,
                    "floor_m2": floors.get(k, {}).get("floor_m2")})  # fmt: skip
    return out + read_official(pack.name)


def road_distances(conn, pack: str, places: list[dict]) -> dict[str, float]:
    """place_id -> metres to the nearest OSM road of the pack, for places within 1 km of one."""
    if not places:
        return {}
    deg = ROAD_SEARCH_M / M_PER_DEG * 1.5
    rows = conn.execute(
        text(
            "WITH p AS (SELECT * FROM unnest(CAST(:ids AS text[]), CAST(:lats AS float8[]), "
            "CAST(:lons AS float8[])) AS t(place_id, lat, lon)) "
            "SELECT p.place_id, (SELECT min(ST_Distance(ST_SetSRID(ST_MakePoint(p.lon, p.lat), "
            "4326)::geography, r.geometry::geography)) FROM osm_roads r WHERE r.region_id = :r "
            "AND ST_DWithin(r.geometry, ST_SetSRID(ST_MakePoint(p.lon, p.lat), 4326), :deg)) "
            "FROM p"
        ),
        {
            "ids": [p["place_id"] for p in places],
            "lats": [p["lat"] for p in places],
            "lons": [p["lon"] for p in places],
            "r": pack,
            "deg": deg,
        },  # fmt: skip
    ).fetchall()
    return {pid: float(m) for pid, m in rows if m is not None and m <= ROAD_SEARCH_M}


def read_cells(conn, pack: str) -> pd.DataFrame:
    rows = conn.execute(
        text(
            "SELECT c.cell_id, ST_Y(c.centroid), ST_X(c.centroid), coalesce(c.population, 0) "
            "FROM region_cells rc JOIN cells c USING (cell_id) "
            "WHERE rc.region_id = :r AND c.res = 8"
        ),
        {"r": pack},
    ).fetchall()
    return pd.DataFrame(rows, columns=["cell_id", "lat", "lon", "people"])


# --- Build and store ------------------------------------------------------------------------------


def build(pack_name: str) -> dict:
    from api.db import engine, init_db

    init_db()
    pack = regions.load(pack_name)
    hazards = set(pack.hazards) - {"heat"}
    t = read_rasters(pack_name)
    lake_cells = corridor_cells(pack)
    with engine.connect() as conn:
        places = candidates(conn, pack)
        roads = road_distances(conn, pack_name, places)
        cells = read_cells(conn, pack_name)
    for p in places:
        lat, lon, tr = p["lat"], p["lon"], t["transform"]
        p["cell_id"] = h3.latlng_to_cell(lat, lon, CELL_RES)
        p["hand_m"] = value_at(t["hand"], tr, lat, lon)
        p["slope_deg"] = value_at(t["slope"], tr, lat, lon)
        up = uphill_max(t["dem_filled"], t["slope"], tr, lat, lon)
        p["uphill_max_deg"] = up
        p["steep_uphill"] = None if up is None else up >= STEEP_DEG
        p["exposure"] = exposure(p["slope_deg"], up)
        p["road_m"] = roads.get(p["place_id"])
        p["in_lake_corridor"] = p["cell_id"] in lake_cells
        p.update(judge(p, hazards))
        p["capacity"] = p.pop("capacity_given", None) or capacity(p.get("floor_m2"))
        p["shelter"] = p["category"] in SHELTER_CATEGORIES
    table = pd.DataFrame(places)
    safe_shelters = table[table["safe"] & table["shelter"]]
    safe_hosp = table[table["safe"] & (table["category"] == "hospital")]
    near = nearest(cells, safe_shelters, NEAREST)
    near_h = nearest(cells, safe_hosp, 1)
    first = near[near["rank"] == 1].set_index("cell_id")["km"] if len(near) else pd.Series()
    lacking = cells[cells["cell_id"].map(first).fillna(np.inf) > GAP_KM]
    pool = table[table["shelter"] & ~table["safe"] & table["flood_safe"] & table["reachable"]]
    near_f = fallback(lacking, pool)
    people = dict(zip(cells["cell_id"], cells["people"], strict=True))
    loads = load_on_nearest(near, people)
    table["people_nearest"] = table["place_id"].map(loads).where(table["safe"] & table["shelter"])
    store(engine, pack_name, table, near, near_h, near_f)
    return summary(table, near, cells, near_f)


def _clean(v):
    if v is None:
        return None
    if isinstance(v, float) and not math.isfinite(v):
        return None
    if isinstance(v, np.generic):
        return v.item()
    return v


def store(engine, pack: str, table, near: pd.DataFrame, near_h: pd.DataFrame, near_f=None):
    cols = ["place_id", "source", "category", "name", "cell_id", "hand_m", "slope_deg",
            "steep_uphill", "uphill_max_deg", "exposure", "road_m", "in_lake_corridor",
            "floor_m2", "capacity", "flood_safe",
            "landslide_safe", "reachable", "safe", "shelter", "reasons", "people_nearest",
            "lat", "lon"]  # fmt: skip
    rows = []
    for rec in table.reindex(columns=cols).to_dict("records"):
        row = {k: _clean(v) for k, v in rec.items()}
        row["r"] = pack
        if row["capacity"] is not None:
            row["capacity"] = int(row["capacity"])
        rows.append(row)
    cell_rows = [{"r": pack, "kind": "shelter", **r} for r in near.to_dict("records")]
    cell_rows += [{"r": pack, "kind": "hospital", **r} for r in near_h.to_dict("records")]
    if near_f is not None:
        cell_rows += [{"r": pack, "kind": "fallback", **r} for r in near_f.to_dict("records")]
    for r in cell_rows:
        r["rank"] = int(r["rank"])
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM cell_safe_places WHERE region_id = :r"), {"r": pack})
        conn.execute(text("DELETE FROM safe_places WHERE region_id = :r"), {"r": pack})
        if rows:
            conn.execute(
                text(
                    "INSERT INTO safe_places (region_id, place_id, source, category, name, "
                    "cell_id, hand_m, slope_deg, steep_uphill, uphill_max_deg, exposure, road_m, "
                    "in_lake_corridor, "
                    "floor_m2, capacity, flood_safe, landslide_safe, reachable, safe, shelter, "
                    "reasons, people_nearest, geometry) VALUES (:r, :place_id, :source, "
                    ":category, :name, :cell_id, :hand_m, :slope_deg, :steep_uphill, "
                    ":uphill_max_deg, :exposure, :road_m, "
                    ":in_lake_corridor, :floor_m2, :capacity, :flood_safe, :landslide_safe, "
                    ":reachable, :safe, :shelter, :reasons, :people_nearest, "
                    "ST_SetSRID(ST_MakePoint(:lon, :lat), 4326))"
                ),
                rows,
            )
        if cell_rows:
            conn.execute(
                text(
                    "INSERT INTO cell_safe_places (region_id, cell_id, kind, rank, place_id, km) "
                    "VALUES (:r, :cell_id, :kind, :rank, :place_id, :km)"
                ),
                cell_rows,
            )


def summary(table: pd.DataFrame, near: pd.DataFrame, cells: pd.DataFrame, near_f=None) -> dict:
    shelters = table[table["shelter"]]
    first = near[near["rank"] == 1].set_index("cell_id")["km"] if len(near) else pd.Series()
    dist = cells["cell_id"].map(first)
    peopled = cells["people"] > 0
    gap = peopled & (dist.isna() | (dist > GAP_KM))
    safe = shelters[shelters["safe"]]
    known = safe["capacity"].dropna()
    fails = {}
    for reasons in shelters.loc[~shelters["safe"], "reasons"]:
        for r in reasons:
            head = r.split(":")[0].split(" (")[0]
            head = "on a slope" if head.startswith("on a slope") else head
            fails[head] = fails.get(head, 0) + 1
    return {
        "candidates": int(len(shelters)),
        "safe": int(len(safe)),
        "safe_with_capacity": int(len(known)),
        "capacity": int(known.sum()),
        "hospitals": int((table["category"] == "hospital").sum()),
        "safe_hospitals": int(((table["category"] == "hospital") & table["safe"]).sum()),
        "people": int(cells["people"].sum()),
        "people_within_2km": int(cells.loc[peopled & ~gap, "people"].sum()),
        "gap_cells": int(gap.sum()),
        "people_in_gaps": int(cells.loc[gap, "people"].sum()),
        "people_in_gaps_with_least_exposed_within_2km": int(
            cells.loc[gap & cells["cell_id"].isin(_within(near_f, GAP_KM)), "people"].sum()
        ),
        "failures": dict(sorted(fails.items(), key=lambda kv: -kv[1])),
    }


def _within(near: pd.DataFrame | None, km: float) -> set[str]:
    if near is None or near.empty:
        return set()
    return set(near.loc[(near["rank"] == 1) & (near["km"] <= km), "cell_id"])


def show(pack: str) -> dict:
    from api.db import engine

    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT name, category, capacity, round(people_nearest) FROM safe_places "
                "WHERE region_id = :r AND safe AND shelter AND people_nearest IS NOT NULL "
                "ORDER BY people_nearest DESC LIMIT 10"
            ),
            {"r": pack},
        ).fetchall()
    return {"busiest": [{"name": n or "(no name)", "category": c, "capacity": cap,
                         "people_nearest": int(p or 0)} for n, c, cap, p in rows]}  # fmt: skip


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m models.safe_places", description=__doc__)
    parser.add_argument("--pack", choices=regions.names())
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--show", choices=regions.names())
    args = parser.parse_args(argv)
    if not (args.pack or args.all or args.show):
        parser.print_help()
        return 1
    for name in regions.names() if args.all else ([args.pack] if args.pack else []):
        print(name, json.dumps(build(name)), flush=True)
    if args.show:
        print(json.dumps(show(args.show), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())

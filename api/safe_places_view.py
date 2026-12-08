"""Safe places per region pack (Stage 34), read-only.

GET /v1/regions/{name}/safe-places                    every checked place (filters below)
GET /v1/regions/{name}/safe-places/gaps               cells with people and no safe shelter near
GET /v1/regions/{name}/cells/{cell_id}/safe-places    the nearest safe shelters and hospital

Built by `python -m models.safe_places`. Not an official shelter list: OSM candidates checked
against terrain, for operators who know which buildings are open.
"""

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import text

import regions
from api.db import engine

router = APIRouter(prefix="/v1/regions", tags=["safe places"])

NOTE = (
    "Not an official shelter list. OpenStreetMap schools, halls and shelters checked against "
    "terrain (height above drainage, slope, steep ground above, glacial-lake corridors) and "
    "roads; capacity is floor area / 3.5 m2 (Sphere), an upper bound. Decision support only."
)
LEAST_NOTE = (
    "No safe shelter within 2 km. These places pass the flood and road checks but NOT the "
    "landslide rule (steep ground at or above them); they are the least exposed of the 10 "
    "nearest, ranked by exposure. Not safe by the rule."
)
FIELDS = (
    "place_id, source, category, name, cell_id, hand_m, slope_deg, steep_uphill, uphill_max_deg, "
    "exposure, road_m, "
    "in_lake_corridor, floor_m2, capacity, flood_safe, landslide_safe, reachable, safe, "
    "shelter, reasons, people_nearest, ST_Y(geometry) AS lat, ST_X(geometry) AS lon"
)

FIELDS_P = ", ".join(  # the same columns from the joined table `p`
    f.replace("geometry", "p.geometry") if " AS " in f else f"p.{f.strip()}"
    for f in FIELDS.split(",")
)


def _pack(name: str):
    if name not in regions.names():
        raise HTTPException(404, f"unknown region {name!r}; choose from {regions.names()}")
    return regions.load(name)


def _place(row) -> dict:
    d = dict(row)
    d["reasons"] = list(d["reasons"] or [])
    for k in ("hand_m", "slope_deg", "uphill_max_deg", "road_m", "floor_m2", "people_nearest"):
        if d[k] is not None:
            d[k] = round(float(d[k]), 1)
    if d.get("exposure") is not None:
        d["exposure"] = round(float(d["exposure"]), 2)
    d["lat"], d["lon"] = round(d["lat"], 6), round(d["lon"], 6)
    return d


@router.get("/{name}/safe-places")
def safe_places(
    name: str,
    safe: bool | None = Query(None, description="only safe (true) or unsafe (false) places"),
    category: str | None = Query(None, description="school, community_hall, shelter, ..."),
    limit: int = Query(5000, ge=1, le=20000),
):
    _pack(name)
    where, params = ["region_id = :r"], {"r": name, "n": limit}
    if safe is not None:
        where.append("safe = :s")
        params["s"] = safe
    if category:
        where.append("category = :c")
        params["c"] = category
    with engine.connect() as conn:
        rows = (
            conn.execute(
                text(
                    f"SELECT {FIELDS} FROM safe_places WHERE {' AND '.join(where)} "
                    "ORDER BY safe DESC, shelter DESC, coalesce(capacity, 0) DESC, place_id "
                    "LIMIT :n"
                ),
                params,
            )
            .mappings()
            .all()
        )
    return {"region": name, "note": NOTE, "count": len(rows), "places": [_place(r) for r in rows]}


@router.get("/{name}/safe-places/gaps")
def gaps(name: str, km: float = Query(2.0, gt=0, le=50)):
    """Cells with people whose nearest safe shelter is further than `km` (or missing)."""
    _pack(name)
    with engine.connect() as conn:
        rows = (
            conn.execute(
                text(
                    "SELECT c.cell_id, round(c.population) AS people, s.km, "
                    "ST_Y(c.centroid) AS lat, ST_X(c.centroid) AS lon "
                    "FROM region_cells rc JOIN cells c USING (cell_id) "
                    "LEFT JOIN cell_safe_places s ON s.region_id = rc.region_id "
                    "AND s.cell_id = c.cell_id AND s.kind = 'shelter' AND s.rank = 1 "
                    "WHERE rc.region_id = :r AND c.res = 8 AND coalesce(c.population, 0) > 0 "
                    "AND (s.km IS NULL OR s.km > :km) ORDER BY c.population DESC"
                ),
                {"r": name, "km": km},
            )
            .mappings()
            .all()
        )
    out = [{"cell_id": r["cell_id"], "people": int(r["people"] or 0),
            "km_to_safe_shelter": None if r["km"] is None else round(float(r["km"]), 2),
            "lat": round(r["lat"], 6), "lon": round(r["lon"], 6)} for r in rows]  # fmt: skip
    return {"region": name, "km": km, "note": NOTE, "cells": len(out),
            "people": sum(r["people"] for r in out), "gaps": out}  # fmt: skip


@router.get("/{name}/cells/{cell_id}/safe-places")
def cell_safe_places(name: str, cell_id: str):
    _pack(name)
    with engine.connect() as conn:
        rows = (
            conn.execute(
                text(
                    f"SELECT s.kind, s.rank, s.km, {FIELDS_P} FROM cell_safe_places s "
                    "JOIN safe_places p ON p.region_id = s.region_id "
                    "AND p.place_id = s.place_id WHERE s.region_id = :r AND s.cell_id = :c "
                    "ORDER BY s.kind DESC, s.rank"
                ),
                {"r": name, "c": cell_id},
            )
            .mappings()
            .all()
        )
    if not rows:
        raise HTTPException(404, f"no safe places stored for cell {cell_id!r} in {name}")
    shelters = [{"rank": r["rank"], "km": round(float(r["km"]), 2), **_place(
        {k: v for k, v in r.items() if k not in ("kind", "rank", "km")})}
        for r in rows if r["kind"] == "shelter"]  # fmt: skip
    hospital = [{"km": round(float(r["km"]), 2), **_place(
        {k: v for k, v in r.items() if k not in ("kind", "rank", "km")})}
        for r in rows if r["kind"] == "hospital"]  # fmt: skip
    least = [{"rank": r["rank"], "km": round(float(r["km"]), 2), **_place(
        {k: v for k, v in r.items() if k not in ("kind", "rank", "km")})}
        for r in rows if r["kind"] == "fallback"]  # fmt: skip
    return {
        "region": name,
        "cell_id": cell_id,
        "note": NOTE,
        "shelters": shelters,
        "hospital": hospital[0] if hospital else None,
        "least_exposed": least,
        "least_exposed_note": LEAST_NOTE if least else None,
    }

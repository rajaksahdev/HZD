"""Command center (Stage 41): one read-only picture per region pack, for the web map.

GET /v1/regions/{name}/command                    people, safe places, gaps, walking times per
                                                  profile, busiest shelters, route pack, lakes
GET /v1/regions/{name}/lakes                      glacial lakes of 0.1 km2 or more (Stage 32b)
GET /v1/regions/{name}/lakes/{gl_id}/countdown    a burst's corridor cells with arrival times
GET /v1/regions/{name}/cell?lat=&lon=             the pack's res-8 cell holding a point

Everything here is TEST and decision support. There are no write routes and nothing from
`alerts` is imported: approving or sending an alert stays in the operator console, behind a
password and a second factor. A lake countdown is a what-if, never a warning.
"""

import json
from functools import lru_cache

import h3
from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import text

import regions
from api.config import settings
from api.db import engine

router = APIRouter(prefix="/v1/regions", tags=["command center"])

NOTE = (
    "TEST. A planning picture built from OpenStreetMap, terrain and past data, not a warning. "
    "Official warnings come from IMD, NDMA, the state and NDRRMA; alerts are approved only in "
    "the operator console."
)
COUNTDOWN_NOTE = (
    "TEST what-if: where water from a burst at this lake would go and when, at 10 and 2.5 m/s "
    "(Stage 32b). Not a forecast that it will burst, and never an alert."
)
GAP_KM = 2.0


def _pack(name: str):
    if name not in regions.names():
        raise HTTPException(404, f"unknown region {name!r}; choose from {regions.names()}")
    return regions.load(name)


def _has(conn, table: str) -> bool:
    return bool(conn.execute(text("SELECT to_regclass(:t)"), {"t": table}).scalar())


def _walks(conn, name: str) -> dict:
    rows = conn.execute(
        text(
            "WITH o AS (SELECT c.cell_id, c.population p FROM region_cells rc JOIN cells c "
            "USING (cell_id) WHERE rc.region_id = :r AND c.res = 8 AND c.population > 0), "
            "s AS (SELECT cell_id, profile, walk_min, flagged_m FROM cell_routes "
            "WHERE region_id = :r AND kind = 'shelter'), "
            "l AS (SELECT cell_id, profile, walk_min FROM cell_routes "
            "WHERE region_id = :r AND kind = 'least_exposed'), "
            "t AS (SELECT sum(p) total FROM o) "
            "SELECT s.profile, "
            "coalesce(sum(o.p) FILTER (WHERE s.walk_min <= 30), 0) / max(t.total), "
            "coalesce(sum(o.p) FILTER (WHERE s.walk_min <= 60), 0) / max(t.total), "
            "coalesce(sum(o.p) FILTER (WHERE least(s.walk_min, coalesce(l.walk_min, s.walk_min)) "
            "<= 60), 0) / max(t.total), "
            "coalesce(sum(o.p) FILTER (WHERE s.flagged_m > 0), 0) / max(t.total), "
            "percentile_cont(0.5) WITHIN GROUP (ORDER BY s.walk_min) "
            "FROM o CROSS JOIN t JOIN s USING (cell_id) "
            "LEFT JOIN l ON l.cell_id = s.cell_id AND l.profile = s.profile GROUP BY s.profile"
        ),
        {"r": name},
    ).fetchall()

    def share(x):
        return None if x is None else round(float(x), 3)

    return {
        p: {"within_30_min": share(a), "within_60_min": share(b),
            "within_60_min_any": share(c), "crossing_flagged_road": share(d),
            "median_walk_min": None if m is None else round(float(m), 1)}
        for p, a, b, c, d, m in rows
    }  # fmt: skip


def _lakes_file(name: str) -> list[dict]:
    path = settings.processed_dir / "upstream" / f"{name}_lakes.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []


@lru_cache(maxsize=8)
def _lake_points(name: str) -> dict[str, tuple[float, float]]:
    from pipelines.sources import himag

    try:
        table = himag.load(name)
    except Exception:  # noqa: BLE001 - no Hi-MAG file for this pack
        return {}
    pts = table.geometry.representative_point()
    return {g: (round(p.y, 5), round(p.x, 5)) for g, p in zip(table["gl_id"], pts, strict=True)}


@router.get("/{name}/command")
def command(name: str):
    pack = _pack(name)
    out = {"region": name, "title": pack.title, "hazards": list(pack.hazards), "note": NOTE,
           "test": True}  # fmt: skip
    with engine.connect() as conn:
        out["people"] = int(
            conn.execute(
                text(
                    "SELECT coalesce(sum(c.population), 0) FROM region_cells rc JOIN cells c "
                    "USING (cell_id) WHERE rc.region_id = :r AND c.res = 8"
                ),
                {"r": name},
            ).scalar()
        )
        if _has(conn, "safe_places"):
            s = conn.execute(
                text(
                    "SELECT count(*) FILTER (WHERE shelter), count(*) FILTER (WHERE shelter AND "
                    "safe), coalesce(sum(capacity) FILTER (WHERE shelter AND safe), 0), "
                    "count(*) FILTER (WHERE shelter AND safe AND capacity IS NOT NULL), "
                    "count(*) FILTER (WHERE category = 'hospital'), "
                    "count(*) FILTER (WHERE category = 'hospital' AND safe) "
                    "FROM safe_places WHERE region_id = :r"
                ),
                {"r": name},
            ).one()
            out["safe_places"] = dict(zip(
                ["candidates", "safe", "capacity", "safe_with_capacity", "hospitals",
                 "safe_hospitals"], [int(x) for x in s], strict=True))  # fmt: skip
            g = conn.execute(
                text(
                    "SELECT count(*), coalesce(sum(c.population), 0) FROM region_cells rc "
                    "JOIN cells c USING (cell_id) LEFT JOIN cell_safe_places s ON "
                    "s.region_id = rc.region_id AND s.cell_id = c.cell_id AND s.kind = 'shelter' "
                    "AND s.rank = 1 WHERE rc.region_id = :r AND c.res = 8 AND c.population > 0 "
                    "AND (s.km IS NULL OR s.km > :km)"
                ),
                {"r": name, "km": GAP_KM},
            ).one()
            out["gaps"] = {"km": GAP_KM, "cells": int(g[0]), "people": int(g[1])}
            busy = conn.execute(
                text(
                    "SELECT place_id, name, category, capacity, people_nearest, "
                    "ST_Y(geometry), ST_X(geometry) FROM safe_places WHERE region_id = :r "
                    "AND safe AND shelter AND people_nearest > 0 "
                    "ORDER BY people_nearest DESC LIMIT 10"
                ),
                {"r": name},
            ).fetchall()
            out["busiest_shelters"] = [
                {"place_id": p, "name": n, "category": c, "capacity": cap,
                 "people_nearest": round(float(pn)),
                 "over_capacity": None if not cap else round(float(pn) / cap, 1),
                 "lat": round(la, 6), "lon": round(lo, 6)}
                for p, n, c, cap, pn, la, lo in busy
            ]  # fmt: skip
        if _has(conn, "cell_routes"):
            out["walks"] = _walks(conn, name)
        if _has(conn, "route_packs"):
            rp = (
                conn.execute(
                    text(
                        "SELECT sequence, created_at, expires_at, bytes, cells FROM route_packs "
                        "WHERE region_id = :r ORDER BY sequence DESC LIMIT 1"
                    ),
                    {"r": name},
                )
                .mappings()
                .first()
            )
            out["route_pack"] = dict(rp) if rp else None
        if _has(conn, "forecast_member_days"):
            ens = conn.execute(
                text("SELECT max(run_time), count(DISTINCT model) FROM forecast_member_days")
            ).one()
            out["ensemble"] = {
                "last_run": ens[0],
                "models": int(ens[1] or 0),
                "note": "Live ECMWF and GEFS members, collected daily (Stage 33).",
            }
    lakes = _lakes_file(name)
    out["lakes"] = {
        "count": len(lakes),
        "people_within_1h": int(sum(x.get("people_1h", 0) for x in lakes)),
        "top": sorted(lakes, key=lambda x: -x.get("people_3h", 0))[:5],
    } if lakes else None  # fmt: skip
    return out


@router.get("/{name}/lakes")
def lakes(name: str):
    _pack(name)
    pts = _lake_points(name)
    rows = []
    for x in _lakes_file(name):
        lat_lon = pts.get(x["gl_id"])
        rows.append({**x, "lat": lat_lon[0] if lat_lon else None,
                     "lon": lat_lon[1] if lat_lon else None})  # fmt: skip
    return {"region": name, "note": COUNTDOWN_NOTE, "count": len(rows), "lakes": rows}


@router.get("/{name}/lakes/{gl_id}/countdown")
def lake_countdown(name: str, gl_id: str):
    _pack(name)
    if gl_id not in {x["gl_id"] for x in _lakes_file(name)}:
        raise HTTPException(404, f"no lake {gl_id!r} of 0.1 km2 or more in {name}")
    from models import upstream

    r = upstream.countdown(name, lake=gl_id)
    features = []
    for c in r["cells"]:
        ring = [[lon, lat] for lat, lon in h3.cell_to_boundary(c["cell_id"])]
        features.append({
            "type": "Feature",
            "geometry": {"type": "Polygon", "coordinates": [ring + [ring[0]]]},
            "properties": {k: c[k] for k in ("cell_id", "km", "fast_h", "slow_h", "people")},
        })  # fmt: skip
    return {
        "type": "FeatureCollection", "region": name, "lake": gl_id, "test": True,
        "note": COUNTDOWN_NOTE, "path_km": r["path_km"], "people": r["people"],
        "path": [[lon, lat] for lat, lon in r["path"]], "features": features,
    }  # fmt: skip


@router.get("/{name}/cell")
def cell_at(
    name: str, lat: float = Query(..., ge=-90, le=90), lon: float = Query(..., ge=-180, le=180)
):
    """The res-8 cell holding a point, if it belongs to the pack (map clicks pick routes)."""
    _pack(name)
    cell = h3.latlng_to_cell(lat, lon, 8)
    with engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT c.population FROM region_cells rc JOIN cells c USING (cell_id) "
                "WHERE rc.region_id = :r AND rc.cell_id = :c AND c.res = 8"
            ),
            {"r": name, "c": cell},
        ).first()
    if row is None:
        raise HTTPException(404, f"({lat}, {lon}) is outside {name}")
    return {"region": name, "cell_id": cell, "people": round(float(row[0] or 0))}

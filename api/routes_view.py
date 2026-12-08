"""Walking routes and signed route packs (Stage 35), read-only.

GET /v1/regions/{name}/cells/{cell_id}/routes   a cell's routes as GeoJSON (?profile=flood)
GET /v1/regions/{name}/route-pack               the latest signed pack (gzip JSON)
GET /v1/regions/{name}/route-pack/info          its sequence, expiry, size, sha256, key_id
GET /v1/regions/{name}/map-pack                 the latest signed offline base map (Stage 39)
GET /v1/regions/{name}/map-pack/info            its sequence, expiry, size, sha256, key_id
GET /v1/pack-keys                               public keys to check pack and map signatures

This module never opens a private key: packs are signed by `python -m models.route_pack` on the
machine that holds secrets/pack_key.pem, and served here as files.
"""

import json

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse
from sqlalchemy import text

import regions
from api.config import settings
from api.db import engine

router = APIRouter(tags=["routes"])

NOTE = (
    "Walking routes built ahead of time per hazard profile. A flagged road is avoided wherever "
    "any other way exists; flagged_m says how far a route still runs on one. least_exposed "
    "places are not safe by the rule. Decision support, not an evacuation order."
)


MAP_NOTE = (
    "Offline base map (Stage 39): streets, water and area outlines under the escape routes. "
    "Map data (c) OpenStreetMap contributors, ODbL 1.0. Signed with the route pack key."
)


def _pack(name: str) -> None:
    if name not in regions.names():
        raise HTTPException(404, f"unknown region {name!r}; choose from {regions.names()}")


@router.get("/v1/regions/{name}/cells/{cell_id}/routes")
def cell_routes(name: str, cell_id: str, profile: str | None = Query(None)):
    _pack(name)
    where, params = "r.region_id = :r AND r.cell_id = :c", {"r": name, "c": cell_id}
    if profile:
        where += " AND r.profile = :p"
        params["p"] = profile
    with engine.connect() as conn:
        rows = (
            conn.execute(
                text(
                    "SELECT r.profile, r.kind, r.place_id, p.name, p.category, p.safe, "
                    "r.road_km, r.walk_min, r.flagged_m, r.snap_m, ST_AsGeoJSON(r.geometry, 6) "
                    "AS geom FROM cell_routes r LEFT JOIN safe_places p ON "
                    "p.region_id = r.region_id AND p.place_id = r.place_id "
                    f"WHERE {where} ORDER BY r.profile, r.kind"
                ),
                params,
            )
            .mappings()
            .all()
        )
    if not rows:
        raise HTTPException(404, f"no routes stored for cell {cell_id!r} in {name}")
    features = [
        {
            "type": "Feature",
            "geometry": json.loads(r["geom"]),
            "properties": {k: r[k] for k in r.keys() if k != "geom"},
        }
        for r in rows
    ]
    return {"type": "FeatureCollection", "region": name, "cell_id": cell_id, "note": NOTE,
            "features": features}  # fmt: skip


_LATEST = {
    "route_packs": "SELECT sequence, created_at, expires_at, key_id, sha256, bytes, cells, path "
    "FROM route_packs WHERE region_id = :r ORDER BY sequence DESC LIMIT 1",
    "map_packs": "SELECT sequence, created_at, expires_at, key_id, sha256, bytes, roads, points, "
    "path FROM map_packs WHERE region_id = :r ORDER BY sequence DESC LIMIT 1",
}


def _latest(name: str, table: str = "route_packs"):
    with engine.connect() as conn:
        row = conn.execute(text(_LATEST[table]), {"r": name}).mappings().first()
    if row is None:
        what = "route pack" if table == "route_packs" else "map pack"
        raise HTTPException(404, f"no {what} for {name}: python -m models.{what.replace(' ', '_')}")
    return row


def _file(row):
    path = (settings.processed_dir / row["path"]).resolve()
    if settings.processed_dir.resolve() not in path.parents or not path.exists():
        raise HTTPException(404, "pack file missing; rebuild it")
    return FileResponse(
        path,
        media_type="application/gzip",
        filename=path.name,
        headers={"X-Pack-Sequence": str(row["sequence"]), "X-Pack-Sha256": row["sha256"]},
    )


@router.get("/v1/regions/{name}/route-pack/info")
def route_pack_info(name: str):
    _pack(name)
    row = _latest(name)
    return {"region": name, "note": NOTE, **{k: row[k] for k in row.keys() if k != "path"}}


@router.get("/v1/regions/{name}/route-pack")
def route_pack(name: str):
    _pack(name)
    return _file(_latest(name))


@router.get("/v1/regions/{name}/map-pack/info")
def map_pack_info(name: str):
    _pack(name)
    row = _latest(name, "map_packs")
    return {"region": name, "note": MAP_NOTE, **{k: row[k] for k in row.keys() if k != "path"}}


@router.get("/v1/regions/{name}/map-pack")
def map_pack(name: str):
    _pack(name)
    return _file(_latest(name, "map_packs"))


@router.get("/v1/pack-keys")
def pack_keys_public():
    with engine.connect() as conn:
        rows = (
            conn.execute(
                text(
                    "SELECT key_id, public_key, created_at, retired_at FROM pack_keys "
                    "ORDER BY created_at"
                )
            )
            .mappings()
            .all()
        )
    return {"keys": [dict(r) for r in rows],
            "note": "Route pack keys only (hzp-). Alert keys are at /v1/alert-keys."}  # fmt: skip

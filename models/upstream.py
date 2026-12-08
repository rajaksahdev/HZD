"""Upstream countdown (Stage 32b): from a burst upstream to arrival times downstream.

python -m models.upstream --pack sikkim --lakes                       lakes and what lies below
python -m models.upstream --pack sikkim --lake GL088195E27912N --at "2023-10-03 22:13"
python -m models.upstream --pack nepal_bagmati --lat 28.27875 --lon 85.37808

HazardLens cannot see a glacial lake burst or a landslide dam give way. This module answers the
next question: once a burst is known (a sensor, a seismic signal, a call from upstream), when
can the water reach each place below it? Output is TEST and is never an alert: nothing here
imports the alert engine.

1. Start: a Hi-MAG lake (its outlet: the lake pixel, or one next to it, where most water drains)
   or a point snapped to the river (the pixel draining most within SNAP_M).
2. Path: the D8 flow directions of the pack's 30 m terrain (pipelines/terrain.py), followed
   downhill to the edge of the terrain or a pit. Distance along it in metres.
3. Arrival: distance / wave speed, with a fixed range: FAST_MS (earliest) and SLOW_MS (latest).
   The range is the spread of published outburst-flood front speeds (modelled 2.5 m/s at Nyalam,
   3.8 m/s mean in Ladakh, about 5.5 m/s observed at Gongbatongsha 2016, near 10 m/s for Lower
   Barun's 49 km in 1.4 h), set before any event was scored and never fitted to one.
4. Corridor: pixels within LATERAL_M of the path and at most RISE_MAX_M above the path pixel
   nearest to them; each takes that path pixel's arrival time. A res-8 cell is in the corridor
   if any of its pixels is; its countdown is the earliest arrival over them.
"""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import h3
import numpy as np
from scipy import ndimage

from api.config import settings

FAST_MS = 10.0  # earliest arrival: flood front at 10 m/s
SLOW_MS = 2.5  # latest arrival: 2.5 m/s
LATERAL_M = 1000.0  # how far from the river the corridor reaches
RISE_MAX_M = 20.0  # and how high above it
SNAP_M = 300.0  # a start point moves to the river pixel draining most within this radius
MIN_LAKE_M2 = 100_000  # lakes listed by --lakes (0.1 km2); smaller ones can still be started
M_PER_DEG = 111_320.0
CELL_RES = 8
HILL_PACKS = ("uttarakhand_alaknanda", "himachal_kullu_mandi", "sikkim", "nepal_bagmati")
TZ = {"nepal_bagmati": "Asia/Kathmandu"}  # clock times for people there; IST elsewhere
# pysheds D8 codes -> (row step, column step)
DIRS = {64: (-1, 0), 128: (-1, 1), 1: (0, 1), 2: (1, 1), 4: (1, 0), 8: (1, -1), 16: (0, -1),
        32: (-1, -1)}  # fmt: skip


# --- Pure steps (arrays in, arrays out) --------------------------------------------------------


def trace(fdir: np.ndarray, start: tuple[int, int]) -> tuple[np.ndarray, np.ndarray]:
    """Rows and columns of the D8 path from start, downhill to the edge, a pit or a loop."""
    h, w = fdir.shape
    r, c = start
    rows, cols, seen = [r], [c], {(r, c)}
    while True:
        step = DIRS.get(int(fdir[r, c]))
        if step is None:
            break
        r2, c2 = r + step[0], c + step[1]
        if not (0 <= r2 < h and 0 <= c2 < w) or (r2, c2) in seen:
            break
        r, c = r2, c2
        seen.add((r, c))
        rows.append(r)
        cols.append(c)
    return np.array(rows), np.array(cols)


def pixel_metres(transform, rows) -> tuple[np.ndarray, float]:
    """East-west pixel size at each row (shrinks with latitude) and the north-south size."""
    lat = transform.f + transform.e * (np.asarray(rows, dtype=float) + 0.5)
    return transform.a * M_PER_DEG * np.cos(np.radians(lat)), abs(transform.e) * M_PER_DEG


def along(rows: np.ndarray, cols: np.ndarray, transform) -> np.ndarray:
    """Distance from the start along the path, metres (0 at the start)."""
    if len(rows) < 2:
        return np.zeros(len(rows))
    dx, dy = pixel_metres(transform, (rows[1:] + rows[:-1]) / 2)
    step = np.hypot(np.diff(rows) * dy, np.diff(cols) * dx)
    return np.concatenate([[0.0], np.cumsum(step)])


def hours(metres, speed_ms: float) -> np.ndarray:
    return np.asarray(metres, dtype=float) / speed_ms / 3600.0


def window_of(rows, cols, shape, pad: int) -> tuple[slice, slice]:
    r0, r1 = max(int(rows.min()) - pad, 0), min(int(rows.max()) + pad + 1, shape[0])
    c0, c1 = max(int(cols.min()) - pad, 0), min(int(cols.max()) + pad + 1, shape[1])
    return slice(r0, r1), slice(c0, c1)


def snap(acc: np.ndarray, rc: tuple[int, int], radius_px: int) -> tuple[int, int]:
    """The pixel draining most within radius_px of rc; rc itself if it already drains at least
    half as much (a point on the river is not moved downstream)."""
    r, c = rc
    w = window_of(np.array([r]), np.array([c]), acc.shape, radius_px)
    sub = np.nan_to_num(acc[w], nan=-1)
    if np.nan_to_num(acc[r, c], nan=-1) >= 0.5 * sub.max():
        return r, c
    i, j = np.unravel_index(int(np.argmax(sub)), sub.shape)
    return w[0].start + int(i), w[1].start + int(j)


def corridor(rows, cols, dist, dem, transform) -> dict:
    """Pixels near the path and not far above it, each with the distance along the path of its
    nearest path pixel. Returns full-raster rows, cols, along and rise arrays."""
    dx_mid, dy = pixel_metres(transform, [float(np.mean(rows))])
    pad = int(np.ceil(LATERAL_M / min(float(dx_mid[0]), dy))) + 1
    w = window_of(rows, cols, dem.shape, pad)
    pr, pc = rows - w[0].start, cols - w[1].start
    on_path = np.zeros((w[0].stop - w[0].start, w[1].stop - w[1].start), dtype=bool)
    on_path[pr, pc] = True
    along_img = np.full(on_path.shape, np.nan)
    along_img[pr, pc] = dist
    dist_m, (ir, ic) = ndimage.distance_transform_edt(
        ~on_path, sampling=(dy, float(dx_mid[0])), return_indices=True
    )
    sub = dem[w].astype("float64")
    rise = sub - sub[ir, ic]
    keep = (dist_m <= LATERAL_M) & np.isfinite(rise) & (rise <= RISE_MAX_M)
    kr, kc = np.nonzero(keep)
    return {
        "rows": kr + w[0].start,
        "cols": kc + w[1].start,
        "along_m": along_img[ir[kr, kc], ic[kr, kc]],
        "rise_m": rise[kr, kc],
    }


def cells_of(rows, cols, transform, res: int = CELL_RES) -> np.ndarray:
    lon = transform.c + transform.a * (np.asarray(cols) + 0.5)
    lat = transform.f + transform.e * (np.asarray(rows) + 0.5)
    return np.array([h3.latlng_to_cell(y, x, res) for y, x in zip(lat, lon, strict=True)])


def cell_table(cor: dict, transform, keep: set[str] | None = None) -> list[dict]:
    """Per res-8 cell: earliest and latest arrival (hours), nearest distance (km), pixels."""
    if len(cor["rows"]) == 0:
        return []
    cells = cells_of(cor["rows"], cor["cols"], transform)
    order = np.argsort(cor["along_m"], kind="stable")
    first: dict[str, float] = {}
    count: dict[str, int] = {}
    for cell, a in zip(cells[order], cor["along_m"][order], strict=True):
        first.setdefault(cell, float(a))
        count[cell] = count.get(cell, 0) + 1
    out = [
        {
            "cell_id": cell,
            "km": round(a / 1000, 2),
            "fast_h": round(float(hours(a, FAST_MS)), 2),
            "slow_h": round(float(hours(a, SLOW_MS)), 2),
            "pixels": count[cell],
        }
        for cell, a in first.items()
        if keep is None or cell in keep
    ]
    return sorted(out, key=lambda r: r["km"])


# --- Pack terrain, lakes and the countdown ------------------------------------------------------


def terrain_dir(pack: str) -> Path:
    return settings.processed_dir / "terrain" / pack


def read_terrain(pack: str) -> dict:
    import rasterio

    out = {}
    for name in ("flowdir", "flowacc", "dem_filled"):
        with rasterio.open(terrain_dir(pack) / f"{name}.tif") as src:
            out[name] = src.read(1)
            out["transform"] = src.transform
    return out


def to_pixel(transform, lat: float, lon: float) -> tuple[int, int]:
    col = int(np.floor((lon - transform.c) / transform.a))
    row = int(np.floor((lat - transform.f) / transform.e))
    return row, col


def to_latlon(transform, row: int, col: int) -> tuple[float, float]:
    return (transform.f + transform.e * (row + 0.5), transform.c + transform.a * (col + 0.5))


def lake_outlet(geometry, t: dict) -> tuple[int, int]:
    """The pixel of the lake (or next to it) that drains most: where the water leaves."""
    from rasterio.features import rasterize

    minx, miny, maxx, maxy = geometry.bounds
    r0, c0 = to_pixel(t["transform"], maxy, minx)
    r1, c1 = to_pixel(t["transform"], miny, maxx)
    w = window_of(np.array([r0, r1]), np.array([c0, c1]), t["flowacc"].shape, 3)
    from rasterio.windows import Window
    from rasterio.windows import transform as wtransform

    win = Window(w[1].start, w[0].start, w[1].stop - w[1].start, w[0].stop - w[0].start)
    mask = rasterize([(geometry, 1)], out_shape=(win.height, win.width),
                     transform=wtransform(win, t["transform"]), all_touched=True) == 1  # fmt: skip
    mask = ndimage.binary_dilation(mask, iterations=2)
    sub = np.where(mask, np.nan_to_num(t["flowacc"][w], nan=-1), -1)
    i, j = np.unravel_index(int(np.argmax(sub)), sub.shape)
    return w[0].start + int(i), w[1].start + int(j)


def lakes(pack: str):
    from pipelines.sources import himag

    return himag.load(pack)


def pack_cell_info(pack: str) -> dict[str, float]:
    """res-8 cell -> people, for the pack (empty without the database)."""
    from sqlalchemy import text

    from api.db import engine

    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT c.cell_id, coalesce(c.population, 0) FROM region_cells rc "
                "JOIN cells c USING (cell_id) WHERE rc.region_id = :r AND c.res = 8"
            ),
            {"r": pack},
        ).fetchall()
    return {cell: float(p) for cell, p in rows}


def places(pack: str, cells: dict[str, dict]) -> list[dict]:
    """OSM hospitals, schools, halls and shelters in corridor cells, with their countdown."""
    from sqlalchemy import text

    from api.db import engine

    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT category, name, ST_Y(geometry), ST_X(geometry) FROM osm_pois "
                "WHERE region_id = :r"
            ),
            {"r": pack},
        ).fetchall()
    out = []
    for category, name, lat, lon in rows:
        cell = h3.latlng_to_cell(lat, lon, CELL_RES)
        if cell in cells:
            out.append({"category": category, "name": name or "(no name)", **cells[cell]})
    return sorted(out, key=lambda r: r["km"])


def countdown(
    pack: str,
    lat: float | None = None,
    lon: float | None = None,
    lake: str | None = None,
    at: datetime | None = None,
    terrain: dict | None = None,
    people: dict[str, float] | None = None,
) -> dict:
    """The countdown for a burst at a lake (Hi-MAG GL_ID) or a point. TEST only."""
    t = terrain or read_terrain(pack)
    tr = t["transform"]
    if lake:
        table = lakes(pack)
        row = table[table["gl_id"] == lake]
        if row.empty:
            raise KeyError(f"{lake} is not a Hi-MAG lake of {pack}")
        start = lake_outlet(row.geometry.iloc[0], t)
        origin = {"lake": lake, "area_m2": float(row["area_m2"].iloc[0])}
    else:
        r, c = to_pixel(tr, lat, lon)
        if not (0 <= r < t["flowdir"].shape[0] and 0 <= c < t["flowdir"].shape[1]):
            raise ValueError(f"({lat}, {lon}) is outside {pack}'s terrain")
        px = min(pixel_metres(tr, [r])[0][0], abs(tr.e) * M_PER_DEG)
        start = snap(t["flowacc"], (r, c), int(round(SNAP_M / px)))
        origin = {"point": [lat, lon]}
    rows, cols = trace(t["flowdir"], start)
    dist = along(rows, cols, tr)
    cor = corridor(rows, cols, dist, t["dem_filled"], tr)
    people = pack_cell_info(pack) if people is None else people
    cells = cell_table(cor, tr, set(people) if people else None)
    for c in cells:
        c["people"] = round(people.get(c["cell_id"], 0.0)) if people else None
    s_lat, s_lon = to_latlon(tr, *start)
    e_lat, e_lon = to_latlon(tr, int(rows[-1]), int(cols[-1]))
    out = {
        "test": True,
        "pack": pack,
        "origin": origin,
        "start": [round(s_lat, 5), round(s_lon, 5)],
        "end": [round(e_lat, 5), round(e_lon, 5)],
        "path_km": round(float(dist[-1]) / 1000, 1),
        "speeds_ms": [FAST_MS, SLOW_MS],
        "corridor": {"lateral_m": LATERAL_M, "rise_max_m": RISE_MAX_M},
        "path": [
            [round(a, 5), round(b, 5)]
            for a, b in (
                to_latlon(tr, int(r), int(c)) for r, c in zip(rows[::10], cols[::10], strict=True)
            )
        ],  # fmt: skip
        "cells": cells,
        "people": round(sum(c["people"] or 0 for c in cells)),
    }
    if at is not None:
        out["at"] = at.isoformat()
    return out


def arrival_at(result: dict, lat: float, lon: float) -> dict | None:
    """The countdown row of the corridor cell holding (lat, lon), or None if it is outside."""
    cell = h3.latlng_to_cell(lat, lon, CELL_RES)
    return next((c for c in result["cells"] if c["cell_id"] == cell), None)


def lake_table(pack: str, min_m2: float = MIN_LAKE_M2) -> list[dict]:
    """Every lake of at least min_m2: where its water goes, and the people within 1, 3 and 6
    hours at the fast speed (the least warning they would get)."""
    t = read_terrain(pack)
    people = pack_cell_info(pack)
    out = []
    table = lakes(pack)
    for _, lake in table[table["area_m2"] >= min_m2].iterrows():
        r = countdown(pack, lake=lake["gl_id"], terrain=t, people=people)
        row = {"gl_id": lake["gl_id"], "type": lake["lake_type"],
               "area_km2": round(lake["area_m2"] / 1e6, 3), "last_year": int(lake["last_year"]),
               "path_km": r["path_km"], "cells": len(r["cells"])}  # fmt: skip
        for h in (1, 3, 6):
            row[f"people_{h}h"] = round(sum(c["people"] or 0 for c in r["cells"]
                                            if c["fast_h"] <= h))  # fmt: skip
        out.append(row)
    return sorted(out, key=lambda r: -r["people_3h"])


def lakes_path(pack: str) -> Path:
    return settings.processed_dir / "upstream" / f"{pack}_lakes.json"


def clock(at: datetime | None, h: float, tz: str) -> str:
    if at is None:
        return f"+{int(h)}h{int(round(h % 1 * 60)):02d}"
    return (
        (at + np.timedelta64(int(round(h * 3600)), "s").item())
        .astimezone(ZoneInfo(tz))
        .strftime("%d %b %H:%M")
    )


def show(result: dict, limit: int = 25) -> None:
    tz = TZ.get(result["pack"], "Asia/Kolkata")
    at = datetime.fromisoformat(result["at"]) if result.get("at") else None
    print("TEST - not a warning. Countdown from", result["origin"], "at", result.get("at", "t0"))
    print(f"path {result['path_km']} km, corridor {len(result['cells'])} cells, "
          f"{result['people']:,} people; speeds {FAST_MS}-{SLOW_MS} m/s")  # fmt: skip
    print(f"{'km':>7} {'earliest':>14} {'latest':>14} {'people':>8}  cell")
    step = max(len(result["cells"]) // limit, 1)
    for c in result["cells"][::step]:
        print(f"{c['km']:7.1f} {clock(at, c['fast_h'], tz):>14} {clock(at, c['slow_h'], tz):>14} "
              f"{c['people'] or 0:8,}  {c['cell_id']}")  # fmt: skip


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--pack", required=True, choices=HILL_PACKS)
    p.add_argument("--lakes", action="store_true", help="every lake of 0.1 km2 or more")
    p.add_argument("--lake", help="Hi-MAG GL_ID")
    p.add_argument("--lat", type=float)
    p.add_argument("--lon", type=float)
    p.add_argument("--at", help="burst time, local (IST; Nepal time for nepal_bagmati)")
    p.add_argument("--places", action="store_true", help="also list OSM places in the corridor")
    a = p.parse_args(argv)
    tz = ZoneInfo(TZ.get(a.pack, "Asia/Kolkata"))
    if a.lakes:
        table = lake_table(a.pack)
        path = lakes_path(a.pack)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(table, indent=1), encoding="utf-8")
        print(f"TEST - {len(table)} lakes of {MIN_LAKE_M2 / 1e6} km2 or more -> {path}")
        print(f"{'lake':18} {'km2':>6} {'path km':>8} {'<=1h':>8} {'<=3h':>8} {'<=6h':>8}")
        for r in table[:20]:
            print(f"{r['gl_id']:18} {r['area_km2']:6.2f} {r['path_km']:8.1f} {r['people_1h']:8,} "
                  f"{r['people_3h']:8,} {r['people_6h']:8,}")  # fmt: skip
        return 0
    if not a.lake and (a.lat is None or a.lon is None):
        p.error("give --lake, or --lat and --lon, or --lakes")
    at = datetime.fromisoformat(a.at).replace(tzinfo=tz) if a.at else None
    result = countdown(a.pack, a.lat, a.lon, a.lake, at)
    show(result)
    if a.places:
        for pl in places(a.pack, {c["cell_id"]: c for c in result["cells"]})[:40]:
            print(f"  {pl['km']:6.1f} km  +{pl['fast_h']:.1f}-{pl['slow_h']:.1f} h  "
                  f"{pl['category']:14} {pl['name']}")  # fmt: skip
    return 0


if __name__ == "__main__":
    sys.exit(main())

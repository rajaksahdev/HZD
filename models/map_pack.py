"""Signed offline base maps (Stage 39): the streets under the escape routes, one file per region.

python -m models.map_pack --pack mumbai     build, sign and register the next map
python -m models.map_pack --all
python -m models.map_pack --check data/processed/map_packs/mumbai_1.json.gz

Decided 2026-12-08: our own small signed file drawn by the app, not map tiles. It is built from
the OSM layers already in the database (Stage 27b) and signed with the route pack key (hzp-),
never the alert key, and checked by the same code as route packs (models.route_pack.check with
the map format), so a phone can trust its streets as it trusts its routes.

**What is in a map** (gzip JSON, `format` "hazardlens.map_pack", version 1):
- `roads`: {"major": [...], "minor": [...], "path": [...]}, encoded polylines (precision 5,
  about 1 m) of every road a person can walk on, plus motorways and trunks as landmarks; lines
  of one class are merged where they meet, then simplified to `simplify_m` metres;
- `water`: coastline, rivers, streams, canals and drains as lines;
- `areas`: [[area id, name, [outline lines]]] of the pack's area layer (Mumbai wards, hill
  districts);
- `region`, `sequence`, `created_at`, `expires_at` (EXPIRY_DAYS: roads change slowly), `bbox`,
  `note` (with the OpenStreetMap attribution the ODbL asks for);
- `key_id` (hzp-) and `signature`, as in a route pack.

The places and routes stay in the route pack: the map only draws what lies under them.
"""

import argparse
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import shapely
from sqlalchemy import text

import regions
from alerts import pack_keys
from api.config import settings
from models import route_pack as rp

FORMAT = "hazardlens.map_pack"
FORMAT_VERSION = 1
EXPIRY_DAYS = 180
SIMPLIFY_M = 5.0
M_PER_DEG = 111_320.0
OUT_DIR = settings.processed_dir / "map_packs"
NOTE = (
    "Offline base map for HazardLens escape routes (Stage 39). Map data (c) OpenStreetMap "
    "contributors, ODbL 1.0 (openstreetmap.org/copyright). Decision support, not an official "
    "evacuation order: follow the instructions of local authorities."
)

# Road classes as the map draws them. Motorways are not walked (models.routing.NOT_WALKABLE)
# but are kept as landmarks; roads under construction or proposed are left out.
MAJOR = frozenset({"motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link",
                   "secondary", "secondary_link"})  # fmt: skip
PATH = frozenset({"footway", "path", "steps", "track", "pedestrian", "bridleway", "cycleway",
                  "corridor"})  # fmt: skip
LEFT_OUT = frozenset({"construction", "proposed", "bus_stop", "stop", "rest_area", "services",
                      "elevator"})  # fmt: skip
CLASSES = ("major", "minor", "path")


def road_class(highway: str) -> str | None:
    if highway in LEFT_OUT:
        return None
    if highway in MAJOR:
        return "major"
    return "path" if highway in PATH else "minor"


def lines_of(geoms, simplify_m: float = SIMPLIFY_M) -> list[str]:
    """Merge lines where they meet, simplify each to `simplify_m` metres and encode them, sorted
    so the same input gives the same file (pure)."""
    geoms = [g for g in geoms if g is not None and not g.is_empty]
    if not geoms:
        return []
    parts = shapely.get_parts(shapely.line_merge(shapely.multilinestrings(
        [p for g in geoms for p in shapely.get_parts(g)])))  # fmt: skip
    simple = shapely.simplify(parts, simplify_m / M_PER_DEG, preserve_topology=False)
    out = []
    for g in simple:
        xy = shapely.get_coordinates(g)
        if len(xy) < 2:
            continue
        enc = rp.encode([(lat, lon) for lon, lat in xy])
        if len(set(rp.decode(enc))) >= 2:  # still a line after rounding to about 1 m
            out.append(enc)
    return sorted(set(out))


def body_for(region: str, roads: dict[str, list[str]], water: list[str], areas: list, bbox,
             sequence: int, now: datetime, simplify_m: float = SIMPLIFY_M) -> dict:  # fmt: skip
    """The unsigned map (pure)."""
    return {
        "format": FORMAT,
        "format_version": FORMAT_VERSION,
        "region": region,
        "sequence": sequence,
        "created_at": now.isoformat(timespec="seconds"),
        "expires_at": (now + timedelta(days=EXPIRY_DAYS)).isoformat(timespec="seconds"),
        "bbox": [round(float(v), 6) for v in bbox],
        "simplify_m": simplify_m,
        "note": NOTE,
        "roads": {c: roads.get(c, []) for c in CLASSES},
        "water": water,
        "areas": sorted(areas),
    }


def check(pack: dict, trusted: dict[str, str], now: datetime, last_sequence: int = 0):
    """As models.route_pack.check, for the map format."""
    return rp.check(pack, trusted, now, last_sequence, fmt=FORMAT)


def build(pack_name: str, now: datetime | None = None) -> dict:
    from api.db import engine, init_db

    init_db()
    now = now or datetime.now(UTC)
    private = pack_keys.load()
    kid = pack_keys.register(private)
    pack = regions.load(pack_name)
    with engine.connect() as conn:
        rrows = conn.execute(
            text("SELECT highway, ST_AsBinary(geometry) FROM osm_roads WHERE region_id = :r"),
            {"r": pack_name},
        ).fetchall()
        wrows = conn.execute(
            text("SELECT ST_AsBinary(geometry) FROM osm_water WHERE region_id = :r"),
            {"r": pack_name},
        ).fetchall()
        arows = conn.execute(
            text(
                "SELECT unit_id, name, ST_AsBinary(ST_Boundary(geometry)) FROM admin_units "
                "WHERE region_id = :r AND layer = :l"
            ),
            {"r": pack_name, "l": pack.area_layer},
        ).fetchall()
        last = conn.execute(
            text("SELECT coalesce(max(sequence), 0) FROM map_packs WHERE region_id = :r"),
            {"r": pack_name},
        ).scalar()
    if not rrows:
        raise SystemExit(f"no roads for {pack_name}: python -m pipelines.ingest --source osm")
    by_class: dict[str, list] = {c: [] for c in CLASSES}
    for highway, wkb in rrows:
        c = road_class(highway)
        if c:
            by_class[c].append(shapely.from_wkb(bytes(wkb)))
    roads = {c: lines_of(g) for c, g in by_class.items()}
    water = lines_of([shapely.from_wkb(bytes(w)) for (w,) in wrows])
    areas = [[unit, name, lines_of([shapely.from_wkb(bytes(wkb))])] for unit, name, wkb in arows]
    body = body_for(pack_name, roads, water, areas, pack.bbox, last + 1, now)
    signed = rp.sign(body, private)
    ok, why = check(signed, {kid: pack_keys.trusted()[kid]}, now, last)
    if not ok:
        raise RuntimeError(f"the new map fails its own check: {why}")
    path = OUT_DIR / f"{pack_name}_{last + 1}.json.gz"
    sha, size = rp.write(signed, path)
    points = sum(len(rp.decode(s)) for c in CLASSES for s in roads[c])
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO map_packs (region_id, sequence, created_at, expires_at, key_id, "
                "sha256, bytes, roads, points, path) VALUES (:r, :s, :c, :e, :k, :h, :b, :n, "
                ":p, :f)"
            ),
            {"r": pack_name, "s": last + 1, "c": now, "e": now + timedelta(days=EXPIRY_DAYS),
             "k": kid, "h": sha, "b": size, "n": sum(len(roads[c]) for c in CLASSES),
             "p": points, "f": path.relative_to(settings.processed_dir).as_posix()},
        )  # fmt: skip
    return {"sequence": last + 1, "path": str(path), "bytes": size, "key_id": kid,
            "lines": {c: len(roads[c]) for c in CLASSES}, "water": len(water),
            "areas": len(areas), "road_points": points}  # fmt: skip


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m models.map_pack", description=__doc__)
    parser.add_argument("--pack", choices=regions.names())
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--check", type=Path, help="check a map file with the registered keys")
    args = parser.parse_args(argv)
    if args.check:
        ok, why = check(rp.read(args.check), pack_keys.trusted(), datetime.now(UTC))
        print(why)
        return 0 if ok else 1
    if not (args.pack or args.all):
        parser.print_help()
        return 1
    for name in regions.names() if args.all else [args.pack]:
        print(name, json.dumps(build(name)), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Building floor area under each OSM safe-place candidate (Stage 34), for its capacity.

python -m pipelines.ingest --region mumbai --source osm_buildings

Stage 27b stored schools, halls, shelters, assembly points and hospitals as points (polygons as
a point inside them) and kept no buildings. Here, in two passes:

1. **Place outlines.** The pack's clipped file (data/processed/osm/<pack>.osm.pbf, Stage 27b)
   gives the outline of every candidate mapped as an area, e.g. a school's grounds.
2. **Buildings.** One pass over the Geofabrik zone file already in the raw zone keeps every way
   tagged `building` whose first node lies within about 350 m of a candidate (H3 res-9 cells
   around each candidate). Its footprint is measured in metres, and `building:levels` (1 when
   missing, at most MAX_LEVELS) gives its floors.

A candidate mapped as an area gets the buildings whose centre lies inside it, or its own outline
when it is itself tagged `building` and holds none. A candidate mapped as a point gets the
building that contains it. Floor area = footprint x floors. Candidates with no building found
get none: their capacity is unknown, not zero.

Output: data/processed/osm/<pack>_place_buildings.json, keyed "<n|w|r><osm id>". No download:
the zone file is the one Stage 27b fetched (catalog.yaml, source geofabrik).
"""

import json
import math
from pathlib import Path

import h3
import osmium
from shapely import STRtree
from shapely import wkb as shapely_wkb
from shapely.geometry import Point, Polygon
from sqlalchemy import text

from api.config import settings
from pipelines.sources import osm_geofabrik

NAME = "osm_buildings"
NEAR_RES = 9  # H3 res 9: edge about 175 m; a candidate's cell and its ring cover about 350 m
MAX_LEVELS = 20
M_PER_DEG = 111_320.0


def out_path(pack_name: str) -> Path:
    return settings.processed_dir / "osm" / f"{pack_name}_place_buildings.json"


def key(osm_type: str, osm_id: int) -> str:
    return f"{osm_type}{osm_id}"


def levels(tags: dict) -> int:
    """Floors from building:levels; 1 when missing or unreadable (pure)."""
    raw = str(tags.get("building:levels", "")).split(";")[0].strip()
    try:
        n = int(math.floor(float(raw)))
    except ValueError:
        return 1
    return min(max(n, 1), MAX_LEVELS)


def area_m2(coords: list[tuple[float, float]]) -> float:
    """Area of a lon/lat ring in square metres (local equirectangular; buildings are small)."""
    if len(coords) < 4:
        return 0.0
    lat0 = math.radians(sum(c[1] for c in coords) / len(coords))
    xy = [(lon * M_PER_DEG * math.cos(lat0), lat * M_PER_DEG) for lon, lat in coords]
    return abs(Polygon(xy).area)


def near_cells(points: list[tuple[float, float]]) -> set[str]:
    """H3 res-9 cells within one ring of each (lat, lon) point."""
    out: set[str] = set()
    for lat, lon in points:
        out |= set(h3.grid_disk(h3.latlng_to_cell(lat, lon, NEAR_RES), 1))
    return out


def place_outlines(path: Path) -> dict[str, dict]:
    """Candidates mapped as areas in the clipped file -> outline and whether it is a building."""
    factory = osmium.geom.WKBFactory()
    out = {}
    for obj in osmium.FileProcessor(str(path)).with_locations().with_areas():
        if not obj.is_area():
            continue
        tags = dict(obj.tags)
        if not osm_geofabrik.category(tags):
            continue
        try:
            shape = shapely_wkb.loads(bytes.fromhex(factory.create_multipolygon(obj)))
        except (osmium.InvalidLocationError, RuntimeError):
            continue
        kind = "w" if obj.from_way() else "r"
        out[key(kind, obj.orig_id())] = {
            "shape": shape,
            "building": "building" in tags,
            "levels": levels(tags),
        }
    return out


def buildings(zone: Path, near: set[str], bbox) -> list[dict]:
    """Closed building ways whose first node is in `near` (and inside the pack's bbox)."""
    out = []
    fp = osmium.FileProcessor(str(zone)).with_locations()
    fp = fp.with_filter(osmium.filter.KeyFilter("building")).with_filter(
        osmium.filter.EntityFilter(osmium.osm.WAY)
    )
    for way in fp:
        nodes = way.nodes
        if len(nodes) < 4 or nodes[0].ref != nodes[-1].ref:
            continue
        try:
            first = nodes[0].location
            if not osm_geofabrik._inside(first.lon, first.lat, bbox):
                continue
            if h3.latlng_to_cell(first.lat, first.lon, NEAR_RES) not in near:
                continue
            coords = [(n.lon, n.lat) for n in nodes]
        except osmium.InvalidLocationError:
            continue
        tags = dict(way.tags)
        out.append({"coords": coords, "area_m2": area_m2(coords), "levels": levels(tags)})
    return out


def assign(points: dict[str, Point], outlines: dict[str, dict], blds: list[dict]) -> dict:
    """Candidate key -> floor_m2, buildings, footprint_m2 (pure)."""
    polys = [Polygon(b["coords"]) for b in blds]
    tree = STRtree(polys) if polys else None
    out = {}
    for k, pt in points.items():
        found: list[int] = []
        outline = outlines.get(k)
        if tree is not None:
            if outline is not None:
                for i in tree.query(outline["shape"]):
                    if outline["shape"].contains(polys[i].centroid):
                        found.append(int(i))
            else:
                found = [int(i) for i in tree.query(pt) if polys[i].contains(pt)][:1]
        if found:
            foot = sum(blds[i]["area_m2"] for i in found)
            floor = sum(blds[i]["area_m2"] * blds[i]["levels"] for i in found)
            out[k] = {"floor_m2": round(floor, 1), "footprint_m2": round(foot, 1),
                      "buildings": len(found)}  # fmt: skip
        elif outline is not None and outline["building"]:
            shape = outline["shape"]
            rings = [list(g.exterior.coords) for g in getattr(shape, "geoms", [shape])]
            foot = sum(area_m2(r) for r in rings)
            out[k] = {"floor_m2": round(foot * outline["levels"], 1),
                      "footprint_m2": round(foot, 1), "buildings": 1}  # fmt: skip
    return out


def ingest(pack, engine) -> dict:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT osm_type, osm_id, ST_Y(geometry), ST_X(geometry) FROM osm_pois "
                "WHERE region_id = :r"
            ),
            {"r": pack.name},
        ).fetchall()
    if not rows:
        raise RuntimeError(f"no OSM places for {pack.name}: run --source osm first")
    points = {key(t.strip(), i): Point(lon, lat) for t, i, lat, lon in rows}
    zone = osm_geofabrik.zone_file(pack.osm.geofabrik_zone)
    clipped = osm_geofabrik.clipped_path(pack.name)
    if zone is None or not clipped.exists():
        raise RuntimeError(f"{pack.name}: zone file or clip missing (run --source osm)")
    outlines = place_outlines(clipped)
    blds = buildings(zone, near_cells([(p.y, p.x) for p in points.values()]), pack.bbox)
    table = assign(points, outlines, blds)
    path = out_path(pack.name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(table, sort_keys=True), encoding="utf-8")
    return {"places": len(points), "outlines": len(outlines), "buildings_near": len(blds),
            "with_floor_area": len(table)}  # fmt: skip

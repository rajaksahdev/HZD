"""OpenStreetMap from Geofabrik's India zone extracts (Stage 27b).

python -m pipelines.ingest --region mumbai --source osm

1. Download the pack's zone (`osm.geofabrik_zone` in region.yaml; western-zone holds Mumbai,
   central-zone holds Chamoli and Rudraprayag) to the raw zone, once, with its checksum.
2. Clip it to the pack's bbox with pyosmium: objects with the tags below that touch the bbox;
   ways stay whole (BackReferenceWriter adds every node they use), so a road crossing the bbox
   edge is not cut. Result: data/processed/osm/<pack>.osm.pbf.
3. Load PostGIS: osm_roads (every highway=* line, with its type), osm_pois (hospitals, schools,
   community halls, shelters, assembly points; polygons as their centroid) and osm_water
   (rivers, streams, canals, drains and the coastline).

Licence: ODbL 1.0, (c) OpenStreetMap contributors; extracts by Geofabrik GmbH.
"""

import json
from datetime import UTC, datetime
from pathlib import Path

import osmium
from shapely import wkb as shapely_wkb
from sqlalchemy import text

from api.config import settings
from pipelines import catalog, store

NAME = "geofabrik"
BASE = "https://download.geofabrik.de/asia/india"
KEYS = ("highway", "amenity", "healthcare", "emergency", "waterway", "natural")
WATER = {"river", "stream", "canal", "drain"}
SKIP_SHELTERS = {"public_transport", "picnic_shelter"}  # bus stops and park shelters
LICENCE = "ODbL 1.0, (c) OpenStreetMap contributors; extract by Geofabrik GmbH"


# --- Tags (pure) ----------------------------------------------------------------------------


def category(tags: dict) -> str | None:
    """The safe-place category of an object's tags, or None."""
    amenity, emergency = tags.get("amenity"), tags.get("emergency")
    if amenity == "hospital" or tags.get("healthcare") == "hospital":
        return "hospital"
    if amenity == "school":
        return "school"
    if amenity == "community_centre":
        return "community_hall"
    if emergency == "assembly_point":
        return "assembly_point"
    if emergency == "shelter":
        return "shelter"
    if amenity == "shelter" and tags.get("shelter_type") not in SKIP_SHELTERS:
        return "shelter"
    return None


def water_kind(tags: dict) -> str | None:
    if tags.get("natural") == "coastline":
        return "coastline"
    kind = tags.get("waterway")
    return kind if kind in WATER else None


def wanted(tags: dict) -> bool:
    return bool("highway" in tags or category(tags) or water_kind(tags))


# --- Download -------------------------------------------------------------------------------


def zone_url(zone: str) -> str:
    if zone == "nepal":  # a country extract, not an India zone (Stage 30b)
        return f"{BASE.rsplit('/', 1)[0]}/nepal-latest.osm.pbf"
    return f"{BASE}/{zone}/{zone}-latest.osm.pbf"


def zone_file(zone: str) -> Path | None:
    files = sorted(settings.raw_dir.glob(f"{NAME}/*/*/*/{zone}-latest.osm.pbf"))
    return files[-1] if files else None


def fetch(zone: str) -> Path:
    """The zone extract, downloaded once (Geofabrik asks for moderate use)."""
    return zone_file(zone) or store.stream_raw(
        NAME, datetime.now(UTC).date(), f"{zone}-latest.osm.pbf", zone_url(zone)
    )


# --- Clip -----------------------------------------------------------------------------------


def _inside(lon: float, lat: float, bbox) -> bool:
    return bbox[0] <= lon <= bbox[2] and bbox[1] <= lat <= bbox[3]


def clip(source: Path, out: Path, bbox) -> dict:
    """Write the wanted objects touching `bbox` to `out`, whole. Returns counts."""
    out.parent.mkdir(parents=True, exist_ok=True)
    counts = {"nodes": 0, "ways": 0, "relations": 0}
    kept_ways: set[int] = set()
    fp = osmium.FileProcessor(str(source)).with_locations()
    fp = fp.with_filter(osmium.filter.KeyFilter(*KEYS))
    with osmium.BackReferenceWriter(str(out), ref_src=str(source), overwrite=True) as writer:
        for obj in fp:
            tags = dict(obj.tags)
            if not wanted(tags):
                continue
            if obj.is_node():
                if obj.location.valid() and _inside(obj.location.lon, obj.location.lat, bbox):
                    writer.add(obj)
                    counts["nodes"] += 1
            elif obj.is_way():
                if any(n.location.valid() and _inside(n.lon, n.lat, bbox) for n in obj.nodes):
                    writer.add(obj)
                    kept_ways.add(obj.id)
                    counts["ways"] += 1
            elif obj.is_relation():
                if any(m.type == "w" and m.ref in kept_ways for m in obj.members):
                    writer.add(obj)
                    counts["relations"] += 1
    return counts


# --- Load -----------------------------------------------------------------------------------


def features(path: Path) -> dict[str, list[dict]]:
    """Roads, POIs and water lines of a (clipped) file, with WKB geometries."""
    factory = osmium.geom.WKBFactory()
    out = {"roads": [], "pois": [], "water": []}
    skipped = 0
    fp = osmium.FileProcessor(str(path)).with_locations().with_areas()
    for obj in fp:
        tags = dict(obj.tags)
        try:
            if obj.is_node():
                cat = category(tags)
                if cat:
                    g = factory.create_point(obj)
                    out["pois"].append(_poi("n", obj.id, cat, tags, g))
            elif obj.is_way():
                if "highway" in tags and tags.get("area") != "yes" and len(obj.nodes) > 1:
                    out["roads"].append(
                        {"osm_id": obj.id, "highway": tags["highway"], "name": tags.get("name"),
                         "g": bytes.fromhex(factory.create_linestring(obj))}
                    )  # fmt: skip
                kind = water_kind(tags)
                if kind and len(obj.nodes) > 1:
                    out["water"].append(
                        {"osm_id": obj.id, "kind": kind, "name": tags.get("name"),
                         "g": bytes.fromhex(factory.create_linestring(obj))}
                    )  # fmt: skip
            elif obj.is_area():
                cat = category(tags)
                if cat:
                    shape = shapely_wkb.loads(bytes.fromhex(factory.create_multipolygon(obj)))
                    kind = "w" if obj.from_way() else "r"
                    out["pois"].append(
                        _poi(kind, obj.orig_id(), cat, tags, shape.representative_point().wkb)
                    )
        except (osmium.InvalidLocationError, RuntimeError):
            skipped += 1
    out["skipped"] = skipped
    return out


def _poi(kind: str, osm_id: int, cat: str, tags: dict, g) -> dict:
    g = bytes.fromhex(g) if isinstance(g, str) else g
    return {"osm_type": kind, "osm_id": osm_id, "category": cat, "name": tags.get("name"),
            "tags": json.dumps(tags, ensure_ascii=False), "g": g}  # fmt: skip


def load(region_id: str, feats: dict, engine) -> dict:
    """Replace the pack's rows in osm_roads, osm_pois and osm_water."""
    with engine.begin() as conn:
        for table in ("osm_roads", "osm_pois", "osm_water"):
            conn.execute(text(f"DELETE FROM {table} WHERE region_id = :r"), {"r": region_id})
        if feats["roads"]:
            conn.execute(
                text(
                    "INSERT INTO osm_roads (region_id, osm_id, highway, name, geometry) "
                    "VALUES (:r, :osm_id, :highway, :name, ST_GeomFromWKB(:g, 4326)) "
                    "ON CONFLICT DO NOTHING"
                ),
                [{"r": region_id, **row} for row in feats["roads"]],
            )
        if feats["pois"]:
            conn.execute(
                text(
                    "INSERT INTO osm_pois (region_id, osm_type, osm_id, category, name, tags, "
                    "geometry) VALUES (:r, :osm_type, :osm_id, :category, :name, "
                    "CAST(:tags AS jsonb), ST_GeomFromWKB(:g, 4326)) ON CONFLICT DO NOTHING"
                ),
                [{"r": region_id, **row} for row in feats["pois"]],
            )
        if feats["water"]:
            conn.execute(
                text(
                    "INSERT INTO osm_water (region_id, osm_id, kind, name, geometry) "
                    "VALUES (:r, :osm_id, :kind, :name, ST_GeomFromWKB(:g, 4326)) "
                    "ON CONFLICT DO NOTHING"
                ),
                [{"r": region_id, **row} for row in feats["water"]],
            )
    return {k: len(v) for k, v in feats.items() if isinstance(v, list)}


def clipped_path(region_id: str) -> Path:
    return settings.processed_dir / "osm" / f"{region_id}.osm.pbf"


def ingest(pack, engine) -> dict:
    zone = pack.osm.geofabrik_zone
    source = fetch(zone)
    catalog.record(
        "osm_geofabrik",
        title="OpenStreetMap, Geofabrik India zone extracts",
        url=f"{BASE}/",
        licence=LICENCE,
        date_range=f"snapshot of {datetime.fromtimestamp(source.stat().st_mtime, UTC):%Y-%m-%d}",
        variables=[
            "roads (highway type)",
            "hospitals",
            "schools",
            "community halls",
            "shelters",
            "assembly points",
            "rivers",
            "streams",
            "canals",
            "drains",
            "coastline",
        ],  # fmt: skip
        files=[source],
        citation="(c) OpenStreetMap contributors",
    )
    counts = clip(source, clipped_path(pack.name), pack.bbox)
    loaded = load(pack.name, features(clipped_path(pack.name)), engine)
    return {"zone": zone, "clipped": counts, "loaded": loaded}

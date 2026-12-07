"""The event labels database (Stage 28): every labelled hazard event of a pack in one table.

python -m pipelines.events --region mumbai                 rebuild the pack's events, print counts
python -m pipelines.events --region uttarakhand_alaknanda
python -m pipelines.events --list                          counts per pack, source and hazard

Sources, each turned into checked rows (`EventRow`); bad rows are dropped and counted:
  flood_csv   labels/flood_events.csv (Mumbai, per ward; flooded = 1, dry_day = 0)
  hill_csv    labels/hill_events.csv (hand-kept major events, each with a source page opened)
  glc         NASA Global Landslide Catalog export (data/raw/glc/, the Stage 10 download)
  reports     citizen reports a person validated (Stage 19); TEST reports never count
  gsi         GSI landslide inventory exports placed in data/manual/gsi/ or data/raw/gsi/:
              BLOCKED until someone exports them from Bhukosh (docs/NEEDS_FROM_ME.md, item 2)
  bipad       Nepal's BIPAD portal (NDRRMA): verified landslide, flood and glacier lake
              incidents, packs in Nepal only (Stage 30b, pipelines/sources/bipad.py)

Days are local (IST) calendar days, as the sources give them; a known time of day is stored
in UTC. Linking to cells (`event_cells`): a ward-level row -> the res-8 cells whose primary
ward it is; a point located to within COARSE_M -> the pack's res-8 cells within that distance;
a coarser point -> its res-5 query cell only (`coarse`), for area-level scoring, never for
cell-level training. The view `cell_day_labels` gives 1 / 0 per cell, day and hazard; a
cell-day with no row is unknown. Heavy rain with no report is not turned into a 0.

Rebuilding replaces the pack's rows, so running it twice gives the same table.
"""

import argparse
import hashlib
import re
import sys
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Literal

import h3
import pandas as pd
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import text

import regions
from api.config import ROOT, settings
from api.db import engine, init_db
from regions import build

FLOOD_CSV = ROOT / "labels" / "flood_events.csv"
HILL_CSV = ROOT / "labels" / "hill_events.csv"
GSI_DIRS = (ROOT / "data" / "manual" / "gsi", settings.raw_dir / "gsi")
COARSE_M = 5000.0
REPORT_M = 100.0
IST = timedelta(hours=5, minutes=30)
GLC_ACCURACY_M = {"exact": 250.0, "1km": 1000.0, "5km": 5000.0, "10km": 10_000.0,
                  "25km": 25_000.0, "50km": 50_000.0, "100km": 100_000.0}  # fmt: skip
Hazard = Literal["flood", "flash_flood", "landslide", "glof", "avalanche"]


class EventRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: str = Field(max_length=96)
    region_id: str
    hazard: Hazard
    label: Literal[0, 1]
    day: date | None
    time_utc: datetime | None = None
    lat: float | None = Field(None, ge=-90, le=90)
    lon: float | None = Field(None, ge=-180, le=180)
    ward_id: str | None = None
    accuracy_m: float | None = Field(None, gt=0)
    source: str
    source_url: str | None = None
    evidence: str | None = None
    confidence: Literal["high", "medium", "low"] | None = None
    reviewed: bool = False
    title: str | None = None
    notes: str | None = None

    @model_validator(mode="after")
    def _checks(self):
        if self.label == 1 and not self.source_url:
            raise ValueError("an event needs a source a person can open")
        if self.source_url and not re.match(r"^(https?://|report:|file:)", self.source_url):
            raise ValueError(f"source_url is not a link: {self.source_url[:40]}")
        if self.day and not date(1900, 1, 1) <= self.day <= datetime.now(UTC).date():
            raise ValueError(f"day out of range: {self.day}")
        if self.time_utc is not None and self.time_utc.tzinfo is None:
            raise ValueError("time_utc must carry a time zone")
        if (self.lat is None) != (self.lon is None):
            raise ValueError("lat and lon go together")
        if self.lat is None and not self.ward_id:
            raise ValueError("an event needs a point or a ward")
        return self

    @property
    def coarse(self) -> bool:
        return self.lat is not None and (self.accuracy_m or 0) > COARSE_M


def ist_to_utc(day: date, hhmm: str) -> datetime:
    """'19:30' IST on a day -> aware UTC datetime."""
    h, m = (int(x) for x in hhmm.split(":"))
    return datetime.combine(day, time(h, m), tzinfo=UTC) - IST


def _id(*parts) -> str:
    return hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()[:10]


def _blank(v) -> str | None:
    return None if v is None or (isinstance(v, float) and pd.isna(v)) or str(v).strip() == "" \
        else str(v).strip()  # fmt: skip


def _in_bbox(pack, lat, lon) -> bool:
    min_lon, min_lat, max_lon, max_lat = pack.bbox
    return min_lon <= lon <= max_lon and min_lat <= lat <= max_lat


def _check(raw: list[dict], pack) -> tuple[list[EventRow], list[str]]:
    rows, rejected = [], []
    for r in raw:
        try:
            row = EventRow(**r)
        except ValidationError as exc:
            rejected.append(f"{r.get('event_id')}: {exc.errors()[0]['msg']}")
            continue
        if row.lat is not None and not _in_bbox(pack, row.lat, row.lon):
            rejected.append(f"{row.event_id}: outside the pack")
            continue
        rows.append(row)
    return rows, rejected


# --- Loaders: raw dicts per source (pure apart from reading files) -----------------------------


def flood_csv(pack, path: Path = FLOOD_CSV) -> list[dict]:
    """Mumbai's hand-kept ward-day table."""
    if pack.area_layer != "ward" or not path.exists():
        return []
    table = pd.read_csv(path, dtype=str, keep_default_na=False)
    out = []
    for r in table.to_dict("records"):
        lat, lon = _blank(r["lat"]), _blank(r["lon"])
        key = _id(r["location"], r["source_url"])
        out.append({
            "event_id": f"flood_csv:{r['date']}:{r['ward_id']}:{key}",
            "region_id": pack.name, "hazard": "flood", "label": int(r["flooded"]),
            "day": r["date"], "ward_id": r["ward_id"],
            "lat": float(lat) if lat else None, "lon": float(lon) if lon else None,
            "source": "flood_csv", "source_url": _blank(r["source_url"]),
            "evidence": _blank(r["evidence"]), "confidence": _blank(r["confidence"]),
            "reviewed": r["reviewed"] == "yes", "title": _blank(r["location"]),
            "notes": _blank(r["notes"]),
        })  # fmt: skip
    return out


def hill_csv(pack, path: Path = HILL_CSV) -> list[dict]:
    """Hand-kept major events; only those inside the pack's bbox."""
    if not path.exists():
        return []
    table = pd.read_csv(path, dtype=str, keep_default_na=False)
    out = []
    for r in table.to_dict("records"):
        lat, lon = float(r["lat"]), float(r["lon"])
        if not _in_bbox(pack, lat, lon):
            continue
        day = date.fromisoformat(r["date"])
        out.append({
            "event_id": f"hill_csv:{r['date']}:{_id(r['place'])}", "region_id": pack.name,
            "hazard": r["hazard"], "label": 1, "day": day,
            "time_utc": ist_to_utc(day, r["time_ist"]) if _blank(r["time_ist"]) else None,
            "lat": lat, "lon": lon, "accuracy_m": float(r["accuracy_m"]),
            "source": "hill_csv", "source_url": r["source_url"], "evidence": "news",
            "confidence": r["confidence"], "reviewed": r["reviewed"] == "yes",
            "title": f"{r['place']}, {r['district']}", "notes": _blank(r["notes"]),
        })  # fmt: skip
    return out


def glc_hazard(category: str) -> str:
    return "avalanche" if str(category).lower() == "snow_avalanche" else "landslide"


def glc(pack, path: Path | None = None) -> list[dict]:
    """NASA Global Landslide Catalog rows inside the pack's bbox."""
    if path is None:
        from models import landslide

        path = landslide.glc_path()
    if path is None:
        return []
    raw = pd.read_csv(path)
    min_lon, min_lat, max_lon, max_lat = pack.bbox
    raw = raw[
        raw["longitude"].between(min_lon, max_lon) & raw["latitude"].between(min_lat, max_lat)
    ]
    out = []
    for r in raw.to_dict("records"):
        acc = GLC_ACCURACY_M.get(str(r.get("location_accuracy")), 50_000.0)  # unknown = coarse
        stamp = pd.to_datetime(r["event_date"], format="%m/%d/%Y %I:%M:%S %p")
        out.append({
            "event_id": f"glc:{int(r['event_id'])}", "region_id": pack.name,
            "hazard": glc_hazard(r.get("landslide_category")), "label": 1,
            "day": stamp.date(), "lat": float(r["latitude"]), "lon": float(r["longitude"]),
            "accuracy_m": acc, "source": "glc", "source_url": _blank(r.get("source_link")),
            "evidence": "news", "confidence": "medium" if acc <= COARSE_M else "low",
            "title": _blank(r.get("event_title")),
            "notes": f"GLC accuracy {r.get('location_accuracy')}; trigger "
                     f"{r.get('landslide_trigger')}; category {r.get('landslide_category')}",
        })  # fmt: skip
    return out


def reports(pack, eng=None) -> list[dict]:
    """Citizen reports a person validated. TEST reports never become labels."""
    if pack.area_layer != "ward":
        return []
    with (eng or engine).connect() as conn:
        found = conn.execute(
            text(
                "SELECT id, observed_at, lat, lon, ward_id, flooding FROM citizen_reports "
                "WHERE status = 'validated' AND NOT coalesce(is_test, false)"
            )
        ).fetchall()
    return [
        {"event_id": f"report:{rid}", "region_id": pack.name, "hazard": "flood",
         "label": int(flooding), "day": (observed.astimezone(UTC) + IST).date(),
         "time_utc": observed.astimezone(UTC), "lat": lat, "lon": lon, "ward_id": ward,
         "accuracy_m": REPORT_M, "source": "reports", "source_url": f"report:{rid}",
         "evidence": "citizen_report", "confidence": "medium", "reviewed": True}
        for rid, observed, lat, lon, ward, flooding in found
    ]  # fmt: skip


def gsi(pack, dirs=GSI_DIRS) -> list[dict]:
    """GSI inventory exports (undated landslide polygons or points), if any were placed."""
    import geopandas as gpd

    out = []
    for folder in dirs:
        for path in sorted(Path(folder).glob("*")):
            if path.suffix.lower() not in (".geojson", ".json", ".gpkg", ".shp"):
                continue
            shapes = gpd.read_file(path).to_crs(4326)
            for i, point in enumerate(shapes.geometry.representative_point()):
                out.append({
                    "event_id": f"gsi:{_id(path.name)}:{i}", "region_id": pack.name,
                    "hazard": "landslide", "label": 1, "day": None,
                    "lat": point.y, "lon": point.x, "accuracy_m": 250.0, "source": "gsi",
                    "source_url": f"file:{path.name}", "evidence": "official",
                    "confidence": "high", "title": path.name,
                })  # fmt: skip
    return out


def bipad(pack) -> list[dict]:
    from pipelines.sources import bipad as source

    return source.rows(pack)


LOADERS = {"flood_csv": flood_csv, "hill_csv": hill_csv, "glc": glc, "reports": reports,
           "gsi": gsi, "bipad": bipad}  # fmt: skip


# --- Database --------------------------------------------------------------------------------

INSERT = text(
    "INSERT INTO events (event_id, region_id, hazard, label, day, time_utc, geometry, ward_id, "
    "accuracy_m, coarse, source, source_url, evidence, confidence, reviewed, title, notes) "
    "VALUES (:event_id, :region_id, :hazard, :label, :day, :time_utc, "
    "CASE WHEN CAST(:lon AS double precision) IS NULL THEN NULL ELSE ST_SetSRID(ST_MakePoint("
    "CAST(:lon AS double precision), CAST(:lat AS double precision)), 4326) END, "
    ":ward_id, :accuracy_m, :coarse, :source, :source_url, :evidence, :confidence, :reviewed, "
    ":title, :notes)"
)
LINK_WARDS = text(
    "INSERT INTO event_cells (event_id, cell_id, res) "
    "SELECT e.event_id, ca.cell_id, 8 FROM events e JOIN cell_admin ca "
    "ON ca.region_id = e.region_id AND ca.layer = 'ward' AND ca.unit_id = e.ward_id "
    "AND ca.is_primary JOIN cells c ON c.cell_id = ca.cell_id AND c.res = 8 "
    "WHERE e.region_id = :r AND e.ward_id IS NOT NULL AND (e.geometry IS NULL OR e.source "
    "= 'flood_csv') ON CONFLICT DO NOTHING"
)
LINK_POINTS = text(
    "INSERT INTO event_cells (event_id, cell_id, res) "
    "SELECT e.event_id, c.cell_id, 8 FROM events e "
    "JOIN region_cells rc ON rc.region_id = e.region_id "
    "JOIN cells c ON c.cell_id = rc.cell_id AND c.res = 8 "
    "WHERE e.region_id = :r AND e.geometry IS NOT NULL AND NOT e.coarse "
    "AND e.source <> 'flood_csv' "
    "AND ST_DWithin(c.geometry::geography, e.geometry::geography, e.accuracy_m) "
    "ON CONFLICT DO NOTHING"
)


def coarse_links(rows: list[EventRow], query_cells: set[str]) -> list[dict]:
    """Coarse events -> their res-5 query cell, when it is one of the pack's (pure)."""
    out = []
    for row in rows:
        if row.coarse:
            q = h3.latlng_to_cell(row.lat, row.lon, 5)
            if q in query_cells:
                out.append({"event_id": row.event_id, "cell_id": q, "res": 5})
    return out


def rebuild(pack, eng=None, loaders=None) -> dict:
    eng = eng or engine
    loaders = loaders or LOADERS
    summary = {}
    rows: list[EventRow] = []
    for name, loader in loaders.items():
        raw = loader(pack, eng) if name == "reports" else loader(pack)
        good, rejected = _check(raw, pack)
        rows += good
        summary[name] = {"rows": len(good), "rejected": len(rejected)}
        if rejected:
            summary[name]["examples"] = rejected[:3]
    query_cells = set(build.query_cells(pack.name))
    with eng.begin() as conn:
        conn.execute(text("DELETE FROM events WHERE region_id = :r"), {"r": pack.name})
        if rows:
            conn.execute(INSERT, [
                {**r.model_dump(), "coarse": r.coarse} for r in rows
            ])  # fmt: skip
        conn.execute(LINK_WARDS, {"r": pack.name})
        conn.execute(LINK_POINTS, {"r": pack.name})
        links = coarse_links(rows, query_cells)
        if links:
            conn.execute(
                text("INSERT INTO event_cells (event_id, cell_id, res) "
                     "VALUES (:event_id, :cell_id, :res) ON CONFLICT DO NOTHING"),
                links,
            )  # fmt: skip
        unlinked = conn.execute(
            text(
                "SELECT e.source, count(*) FROM events e WHERE e.region_id = :r AND NOT EXISTS "
                "(SELECT 1 FROM event_cells ec WHERE ec.event_id = e.event_id) GROUP BY 1"
            ),
            {"r": pack.name},
        ).fetchall()
    for source, n in unlinked:
        summary[source]["outside_area"] = n
    if "gsi" in summary and not summary["gsi"]["rows"]:
        summary["gsi"]["blocked"] = "no GSI export in data/manual/gsi/ (NEEDS_FROM_ME item 2)"
    return summary


def counts(eng=None) -> list[tuple]:
    with (eng or engine).connect() as conn:
        return conn.execute(
            text(
                "SELECT region_id, source, hazard, label, count(*), count(*) FILTER (WHERE coarse) "
                "FROM events GROUP BY 1, 2, 3, 4 ORDER BY 1, 2, 3, 4"
            )
        ).fetchall()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--region", choices=regions.names())
    parser.add_argument("--list", action="store_true")
    args = parser.parse_args(argv)
    if not (args.region or args.list):
        parser.error("give --region or --list")
    init_db()
    if args.region:
        build.set_query_cells(args.region)
        for source, info in rebuild(regions.load(args.region)).items():
            print(f"{args.region} {source}: {info}")
    print("pack                   source     hazard       label  events  coarse")
    for region, source, hazard, label, n, coarse in counts():
        print(f"{region:22} {source:10} {hazard:12} {label:5} {n:7} {coarse:7}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

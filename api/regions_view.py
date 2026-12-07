"""Region packs on the map: every pack's outline, its labelled events and their replays.

Read-only. The live forecast still covers Mumbai's wards only (the /v1/wards routes); for the
other packs the map shows what the Stage 29 time machine issued on past event days. Everything
these routes return from the replay database is TEST (replay/migrations/001_replay.sql).
"""

import json
from datetime import date
from functools import lru_cache

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

import regions
from api.db import engine
from replay import db as replay_db
from replay.run import HAZARDS as REPLAY_HAZARD

router = APIRouter(prefix="/v1/regions", tags=["regions"])

LIVE = {"mumbai"}  # packs with a live ward forecast (Stages 6-15)
LEVEL = {0: "green", 1: "yellow", 2: "orange", 3: "red"}
REPLAY_NOTE = (
    "TEST replay of a past day: the Stage 29 baseline rule (rain + HAND or slope) run as of the "
    "morning of the day. Not a forecast and not a warning. ERA5 rain is far below gauge totals "
    "on extreme days, so most events stay green or yellow here."
)


def _pack(name: str):
    if name not in regions.names():
        raise HTTPException(404, f"unknown region {name!r}; choose from {regions.names()}")
    return regions.load(name)


def _replay_rows(sql: str, params: dict) -> list:
    """Rows from the replay database; none when it was never made."""
    try:
        with replay_db.engine().connect() as conn:
            return conn.execute(text(sql), params).mappings().all()
    except (OperationalError, RuntimeError):
        return []


@router.get("")
def list_regions():
    """Every region pack with its size, people, districts and how many event days it has."""
    with engine.connect() as conn:
        sizes = {
            r.region_id: r
            for r in conn.execute(
                text(
                    "SELECT rc.region_id, count(*) AS cells, sum(c.population) AS people "
                    "FROM region_cells rc JOIN cells c USING (cell_id) WHERE c.res = 8 "
                    "GROUP BY rc.region_id"
                )
            )
        }
        districts: dict[str, list[str]] = {}
        for r in conn.execute(
            text("SELECT region_id, name FROM admin_units WHERE layer = 'district' ORDER BY name")
        ):
            districts.setdefault(r.region_id, []).append(r.name)
        events = {
            r.region_id: r
            for r in conn.execute(
                text(
                    "SELECT region_id, count(*) AS n, count(DISTINCT day) AS days "
                    "FROM events WHERE label = 1 GROUP BY region_id"
                )
            )
        }
    replayed = {
        r["region_id"]: r["days"]
        for r in _replay_rows(
            "SELECT e.region_id, count(DISTINCT (e.event_day, e.hazard)) AS days "
            "FROM event_replays e "
            "JOIN replay_runs r USING (run_id) WHERE e.lead_days = 0 AND NOT r.synthetic "
            "GROUP BY e.region_id",
            {},
        )
    }
    out = []
    for name in regions.names():
        pack = regions.load(name)
        size = sizes.get(name)
        ev = events.get(name)
        out.append(
            {
                "name": name,
                "title": pack.title,
                "country": pack.country,
                "bbox": list(pack.bbox),
                "hazards": list(pack.hazards),
                "languages": list(pack.languages),
                "live": name in LIVE,
                "built": size is not None,
                "cells": size.cells if size else 0,
                "people": round(size.people) if size and size.people else None,
                "districts": districts.get(name, []),
                "events": ev.n if ev else 0,
                "event_days": ev.days if ev else 0,
                "replayed_days": replayed.get(name, 0),
            }
        )
    # Mumbai (live) first, then by title.
    out.sort(key=lambda r: (not r["live"], r["title"]))
    return {"regions": out, "note": REPLAY_NOTE}


@lru_cache(maxsize=16)
def _outline(name: str) -> dict:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT layer, unit_id, name, ST_AsGeoJSON(ST_SimplifyPreserveTopology("
                "geometry, 0.0008), 5) AS g FROM admin_units WHERE region_id = :r "
                "AND layer IN ('district', 'ward') ORDER BY layer, unit_id"
            ),
            {"r": name},
        ).all()
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": json.loads(r.g),
                "properties": {"layer": r.layer, "unit_id": r.unit_id, "name": r.name},
            }
            for r in rows
        ],
    }


@router.get("/{name}/outline")
def outline(name: str):
    """District (and, for Mumbai, ward) outlines of a pack, simplified for the map."""
    _pack(name)
    return _outline(name)


def _summary(row) -> dict:
    return {
        "run_id": row["run_id"],
        "mode": row["mode"],
        "issued_at": row["issued_at"].isoformat(),
        "max_level": LEVEL[int(row["max_level"])],
        "event_cells": int(row["event_cells"]),
        "cells_orange": int(row["cells_orange"]),
        "pack_orange": int(row["pack_orange"]),
    }


@router.get("/{name}/events")
def region_events(name: str):
    """Labelled event days of a pack with what the replay issued at lead 0, and event points."""
    _pack(name)
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT event_id, day, hazard, title, source, source_url, confidence, coarse, "
                "ST_X(geometry) AS lon, ST_Y(geometry) AS lat, ward_id FROM events "
                "WHERE region_id = :r AND label = 1 ORDER BY day DESC NULLS LAST, event_id"
            ),
            {"r": name},
        ).mappings().all()  # fmt: skip
    replays = {
        (r["event_day"], r["hazard"]): r
        for r in _replay_rows(
            "SELECT DISTINCT ON (e.event_day, e.hazard) e.event_day, e.hazard, e.run_id, "
            "e.event_cells, e.max_level, e.cells_orange, e.pack_orange, r.mode, r.issued_at "
            "FROM event_replays e JOIN replay_runs r USING (run_id) "
            "WHERE e.region_id = :r AND e.lead_days = 0 AND NOT r.synthetic "
            "ORDER BY e.event_day, e.hazard, e.max_level DESC",
            {"r": name},
        )
    }
    days: dict[tuple, dict] = {}
    points = []
    undated = 0
    for e in rows:
        if e["lat"] is not None:
            points.append(
                {
                    "type": "Feature",
                    "geometry": {"type": "Point", "coordinates": [e["lon"], e["lat"]]},
                    "properties": {
                        "event_id": e["event_id"],
                        "day": e["day"].isoformat() if e["day"] else None,
                        "hazard": e["hazard"],
                        "title": e["title"],
                    },
                }
            )
        if e["day"] is None:
            undated += 1
            continue
        rh = REPLAY_HAZARD.get(e["hazard"])
        key = (e["day"], rh or e["hazard"])
        d = days.setdefault(
            key,
            {
                "day": e["day"].isoformat(),
                "hazard": rh,
                "kinds": [],
                "events": 0,
                "titles": [],
                "sources": [],
                "points": [],
            },
        )
        d["events"] += 1
        if e["hazard"] not in d["kinds"]:
            d["kinds"].append(e["hazard"])
        if e["title"] and e["title"] not in d["titles"] and len(d["titles"]) < 3:
            d["titles"].append(e["title"])
        if e["source_url"] and e["source_url"] not in d["sources"] and len(d["sources"]) < 3:
            d["sources"].append(e["source_url"])
        if e["lat"] is not None:
            d["points"].append([round(e["lon"], 5), round(e["lat"], 5)])
    out = []
    for (day, h), d in days.items():
        hit = replays.get((day, h)) if d["hazard"] else None
        d["replay"] = _summary(hit) if hit else None
        if hit:
            d["why_not"] = None
        elif d["hazard"] is None:
            d["why_not"] = "no_rule"  # avalanche: no rain rule
        else:
            d["why_not"] = "no_rain"  # no archived run and no complete ERA5 window
        out.append(d)
    out.sort(key=lambda d: d["day"], reverse=True)
    return {
        "region": name,
        "days": out,
        "undated": undated,
        "points": {"type": "FeatureCollection", "features": points},
        "note": REPLAY_NOTE,
    }


@router.get("/{name}/replay")
def region_replay(
    name: str,
    day: date,
    hazard: str = Query(pattern="^(flood|landslide)$"),
):
    """The replay cells (yellow and up) of one event day at lead 0, as GeoJSON, with counts."""
    _pack(name)
    found = _replay_rows(
        "SELECT e.run_id, e.event_cells, e.max_level, e.cells_orange, e.pack_orange, r.mode, "
        "r.issued_at FROM event_replays e JOIN replay_runs r USING (run_id) "
        "WHERE e.region_id = :r AND e.event_day = :d AND e.hazard = :h AND e.lead_days = 0 "
        "AND NOT r.synthetic "
        "ORDER BY e.max_level DESC LIMIT 1",
        {"r": name, "d": day, "h": hazard},
    )
    if not found:
        raise HTTPException(404, f"no replay of {hazard} on {day} in {name}")
    run = found[0]
    risk = {
        r["cell_id"]: r
        for r in _replay_rows(
            "SELECT cell_id, level, rain_mm, rain3_mm FROM cell_risk "
            "WHERE run_id = :id AND hazard = :h AND day = :d",
            {"id": run["run_id"], "h": hazard, "d": day},
        )
    }
    with engine.connect() as conn:
        total, people = conn.execute(
            text(
                "SELECT count(*), coalesce(sum(c.population), 0) FROM region_cells rc "
                "JOIN cells c USING (cell_id) WHERE rc.region_id = :r AND c.res = 8"
            ),
            {"r": name},
        ).one()
        cells = (
            conn.execute(
                text(
                    "SELECT cell_id, ST_AsGeoJSON(geometry, 5) AS g, population FROM cells "
                    "WHERE cell_id = ANY(:ids)"
                ),
                {"ids": list(risk)},
            ).all()
            if risk
            else []
        )
    features = []
    counts = {"green": 0, "yellow": 0, "orange": 0, "red": 0}
    people_orange = 0.0
    top_rain = None
    for c in cells:
        r = risk[c.cell_id]
        level = LEVEL[int(r["level"])]
        counts[level] += 1
        if r["level"] >= 2:
            people_orange += c.population or 0
        rain = r["rain_mm"] if hazard == "flood" else r["rain3_mm"]
        if rain is not None:
            top_rain = rain if top_rain is None else max(top_rain, rain)
        features.append(
            {
                "type": "Feature",
                "geometry": json.loads(c.g),
                "properties": {
                    "cell_id": c.cell_id,
                    "severity": level,
                    "rain_mm": None if rain is None else round(float(rain), 1),
                },
            }
        )
    counts["green"] = int(total) - sum(v for k, v in counts.items() if k != "green")
    return {
        "type": "FeatureCollection",
        "features": features,
        "summary": {
            **_summary(run),
            "day": day.isoformat(),
            "hazard": hazard,
            "rain_kind": "day" if hazard == "flood" else "three_days",
            "counts": counts,
            "cells": int(total),
            "people": round(float(people)),
            "people_orange": round(people_orange),
            "top_rain_mm": None if top_rain is None else round(float(top_rain), 1),
            "is_test": True,
        },
        "note": REPLAY_NOTE,
    }

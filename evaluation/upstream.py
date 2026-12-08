"""Stage 32b: the upstream countdown replayed on four floods that came from upstream.

python -m evaluation.upstream          writes docs/model_cards/upstream_countdown.md
(also run by python -m evaluation --card all)

Starts and timed checks are in labels/upstream_starts.csv, each with the page it came from. For
every event, the countdown is run from its start, and three things are reported:
- timing: where a reported arrival time exists (Chungthang, 2023), is it inside the window?
- footprint: the event's labelled points (events table, the start day and the next, flood,
  flash flood, lake outburst and landslide) inside the corridor or within their own accuracy of
  it, with the countdown each would have had;
- cost: corridor cells and people.
Nothing is fitted: the speeds and corridor are fixed in models/upstream.py.
"""

import math
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import h3
import pandas as pd
from sqlalchemy import text

from evaluation import card, data
from models import upstream

STARTS = card.ROOT / "labels" / "upstream_starts.csv"
HAZARDS = ("flood", "flash_flood", "glof", "landslide")
COMMAND = "python -m evaluation.upstream"
TITLES = {
    "kedarnath_2013": "Kedarnath, 17 Jun 2013 (Chorabari lake breach)",
    "south_lhonak_2023": "South Lhonak, 3-4 Oct 2023 (lake outburst, Teesta)",
    "melamchi_2021": "Melamchi, 15-16 Jun 2021 (debris flood)",
    "rasuwagadhi_2025": "Rasuwagadhi, 8 Jul 2025 (lake outburst in Tibet)",
}


def read_starts(path: Path = STARTS) -> dict[str, dict]:
    """event -> {start: row, checks: [rows]}."""
    table = pd.read_csv(path, dtype=str, keep_default_na=False)
    out: dict[str, dict] = {}
    for r in table.to_dict("records"):
        ev = out.setdefault(r["event"], {"start": None, "checks": []})
        if r["role"] == "start":
            ev["start"] = r
        else:
            ev["checks"].append(r)
    return out


def local_time(pack: str, day: str, hhmm: str) -> datetime | None:
    if not hhmm:
        return None
    tz = ZoneInfo(upstream.TZ.get(pack, "Asia/Kolkata"))
    return datetime.fromisoformat(f"{day}T{hhmm}").replace(tzinfo=tz)


def km_between(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat = math.radians((a[0] + b[0]) / 2)
    return math.hypot(a[0] - b[0], (a[1] - b[1]) * math.cos(lat)) * upstream.M_PER_DEG / 1000


def nearest(result: dict, lat: float, lon: float) -> tuple[dict | None, float]:
    """The corridor cell nearest (lat, lon) and its distance in km (0 if the point is inside)."""
    inside = upstream.arrival_at(result, lat, lon)
    if inside:
        return inside, 0.0
    best, dist = None, math.inf
    for c in result["cells"]:
        d = km_between(h3.cell_to_latlng(c["cell_id"]), (lat, lon))
        if d < dist:
            best, dist = c, d
    return best, dist


def score_point(result: dict, lat: float, lon: float, accuracy_m: float) -> dict:
    cell, dist = nearest(result, lat, lon)
    hit = cell is not None and dist <= max(accuracy_m, 0) / 1000
    return {
        "km_off": round(dist, 1),
        "in_corridor": bool(hit),
        "km_along": cell["km"] if hit else None,
        "fast_h": cell["fast_h"] if hit else None,
        "slow_h": cell["slow_h"] if hit else None,
    }


def check_timing(result: dict, at: datetime | None, check: dict) -> dict:
    """Reported arrival against the window [at + fast, at + slow] at the check point."""
    reported = local_time(result["pack"], check["day"], check["time_local"])
    cell, dist = nearest(result, float(check["lat"]), float(check["lon"]))
    out = {"place": check["place"], "reported": reported, "km_off": round(dist, 1)}
    if at is None or reported is None or cell is None:
        return {**out, "inside": None}
    elapsed = (reported - at).total_seconds() / 3600
    earliest = at + timedelta(hours=cell["fast_h"])
    latest = at + timedelta(hours=cell["slow_h"])
    return {
        **out,
        "km_along": cell["km"],
        "earliest": earliest,
        "latest": latest,
        "elapsed_h": round(elapsed, 2),
        "inside": earliest <= reported <= latest,
        "implied_ms": round(cell["km"] * 1000 / (elapsed * 3600), 1) if elapsed > 0 else None,
    }


def labelled(conn, pack: str, day: date) -> list[dict]:
    rows = conn.execute(
        text(
            "SELECT day, hazard, source, title, ST_Y(geometry), ST_X(geometry), accuracy_m "
            "FROM events WHERE region_id = :p AND label = 1 AND day BETWEEN :a AND :b "
            "AND hazard = ANY(:h) ORDER BY day, title"
        ),
        {"p": pack, "a": day, "b": day + timedelta(days=1), "h": list(HAZARDS)},
    ).fetchall()
    keys = ("day", "hazard", "source", "title", "lat", "lon", "accuracy_m")
    return [dict(zip(keys, r, strict=True)) for r in rows]


def score_event(name: str, ev: dict, conn) -> dict:
    s = ev["start"]
    pack = s["pack"]
    at = local_time(pack, s["day"], s["time_local"])
    if s["lake"]:
        result = upstream.countdown(pack, lake=s["lake"], at=at)
    else:
        result = upstream.countdown(pack, float(s["lat"]), float(s["lon"]), at=at)
    points = []
    for p in labelled(conn, pack, date.fromisoformat(s["day"])):
        points.append({**p, **score_point(result, p["lat"], p["lon"], p["accuracy_m"] or 0)})
    return {
        "event": name,
        "pack": pack,
        "start": s,
        "at": at,
        "result": result,
        "checks": [check_timing(result, at, c) for c in ev["checks"]],
        "points": points,
    }


def lake_summary(pack: str, top: int = 3) -> list[dict]:
    import json

    path = upstream.lakes_path(pack)
    if not path.exists():
        return []
    rows = json.loads(path.read_text(encoding="utf-8"))
    return [r for r in rows if r["people_6h"] > 0][:top]  # water that leaves the pack at once


def _h(v) -> str:
    if v is None:
        return "-"
    return f"{int(v * 60)} min" if v < 1 else f"{v:.1f} h"


def _t(d: datetime | None) -> str:
    return d.strftime("%d %b %H:%M") if d else "-"


def write_card(scored: list[dict]) -> Path:
    events = [
        "| Event | Start | Path | Corridor cells | People in corridor | Labelled points in it |",
        "|---|---|---|---|---|---|",
    ]
    for e in scored:
        r = e["result"]
        inside = sum(p["in_corridor"] for p in e["points"])
        start = e["start"]["place"] + (f", {e['start']['time_local']}" if e["at"] else "")
        events.append(
            f"| {TITLES.get(e['event'], e['event'])} | {start} | {r['path_km']} km | "
            f"{len(r['cells'])} | {r['people']:,} | {inside} of {len(e['points'])} |"
        )
    timing = [
        "| Event | Place | Along the path | Reported | Window (fast-slow) | Inside | "
        "Implied speed |",
        "|---|---|---|---|---|---|---|",
    ]
    n_checks = 0
    for e in scored:
        for c in e["checks"]:
            n_checks += 1
            window = f"{_t(c.get('earliest'))} to {_t(c.get('latest'))}"
            inside = {True: "yes", False: "**no**", None: "-"}[c["inside"]]
            timing.append(
                f"| {TITLES.get(e['event'], e['event'])} | {c['place']} | "
                f"{c.get('km_along', '-')} km | {_t(c['reported'])} | {window} | {inside} | "
                f"{c.get('implied_ms') or '-'} m/s |"
            )
    points = [
        "| Event | Labelled point | Day | Hazard | Source | Off the corridor | In it | "
        "Countdown (fast-slow) |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for e in scored:
        for p in e["points"]:
            cd = "-"
            if p["in_corridor"]:
                cd = "the start" if p["km_along"] < 1 else f"{_h(p['fast_h'])} to {_h(p['slow_h'])}"
            points.append(
                f"| {TITLES.get(e['event'], e['event']).split(',')[0]} | {p['title']} | "
                f"{p['day']} | {p['hazard']} | {p['source']} | {p['km_off']} km "
                f"(accuracy {(p['accuracy_m'] or 0) / 1000:g} km) | "
                f"{'yes' if p['in_corridor'] else 'no'} | {cd} |"
            )
    lakes = ["| Pack | Lake (Hi-MAG) | km2 | Path | People within 1 h | 3 h | 6 h |",
             "|---|---|---|---|---|---|---|"]  # fmt: skip
    for pack in upstream.HILL_PACKS:
        for lk in lake_summary(pack):
            lakes.append(
                f"| {card.PACK_NAMES.get(pack, pack)} | {lk['gl_id']} | {lk['area_km2']:.2f} | "
                f"{lk['path_km']} km | {lk['people_1h']:,} | {lk['people_3h']:,} | "
                f"{lk['people_6h']:,} |"
            )
    lines = [
        "# Upstream countdown: card",
        "",
        f"Date: {date.today().isoformat()} · Command: `{COMMAND}` (also in "
        "`python -m evaluation --card all`)",
        "",
        "Generated by `evaluation/upstream.py` from `labels/upstream_starts.csv`, the events "
        "table and the pack terrain. Do not edit by hand. Nothing is fitted, so nothing is "
        "registered; nothing here is a warning (TEST).",
        "",
        "## What it does",
        "",
        "- It does **not** predict a burst. Given a burst upstream (a lake, a landslide dam, a "
        "river point) and its time, it gives each place below an earliest and a latest arrival.",
        "- Path: D8 flow directions of the 30 m Copernicus terrain, from the lake outlet (Hi-MAG "
        "2008-2017 outline) or a point snapped to the river within "
        f"{upstream.SNAP_M:g} m, downhill to the edge of the pack's terrain.",
        f"- Arrival: distance along the path at {upstream.FAST_MS:g} m/s (earliest) and "
        f"{upstream.SLOW_MS:g} m/s (latest): the spread of published outburst-flood front "
        "speeds, fixed before any event was scored.",
        f"- Corridor: within {upstream.LATERAL_M:g} m of the path and at most "
        f"{upstream.RISE_MAX_M:g} m above it; a res-8 cell is in it if any of its pixels is.",
        "",
        "## The four events",
        "",
        *events,
        "",
        "Every rain rule left these days green or yellow (`baseline_rule_flood.md`): the water "
        "came from upstream, not from rain on the cells.",
        "",
        "## Timing (only where an arrival time is on a source page)",
        "",
        *timing,
        "",
        f"{n_checks} timed arrival in all: too few to say how good the speeds are, only that "
        "the one check falls inside the window. Distances along a D8 path run longer than the "
        "river (it zig-zags on the 30 m grid).",
        "",
        "## Labelled points around the events (start day and next day)",
        "",
        "In it: the point's res-8 cell is in the corridor, or the corridor is within the "
        "point's stated accuracy. Points far off the path on the same day are other floods "
        "and landslides (one storm gives many), not misses of the countdown. BIPAD points are "
        "the centre of the ward an incident was reported in, so a ward named after a river "
        "place (Rasuwagadhi, Gosaikunda-2) can sit kilometres up the hillside from the river.",
        "",
        *points,
        "",
        "## Lakes with the most people below them (fast speed)",
        "",
        "From `python -m models.upstream --pack <pack> --lakes` (lakes of 0.1 km2 or more). "
        "Size is not danger: no lake here has been assessed for how likely it is to burst. "
        "Lakes whose water leaves the pack's terrain straight away are not shown.",
        "",
        *lakes,
        "",
        "## Known limits",
        "",
        "- The countdown starts only when someone knows a burst happened; HazardLens has no "
        "lake sensors, seismic feed or upstream gauges.",
        "- One timed check (Chungthang). Kedarnath, Melamchi and Rasuwagadhi have no arrival "
        "times on pages that could be opened, so only their footprint is shown.",
        "- A speed range, not a flood model: no volume, no attenuation, no debris; the corridor "
        "is a fixed width and height, so far downstream it is too wide for a small flood and "
        "too narrow for a big one.",
        "- Hi-MAG ends in 2017 and misses small lakes (Chorabari, the Tibetan lake behind "
        "Rasuwagadhi). Melamchi's start lake is one of four nearby, not confirmed.",
        "- Labelled points are coarse (ward centres in Nepal, 1-25 km elsewhere).",
        "",
    ]
    path = card.CARDS / "upstream_countdown.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def run(path: Path = STARTS) -> Path:
    with data.live() as conn:
        scored = [score_event(name, ev, conn) for name, ev in read_starts(path).items()]
    return write_card(scored)


def main(argv: list[str] | None = None) -> int:
    path = run()
    print(f"wrote {path.relative_to(card.ROOT).as_posix()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

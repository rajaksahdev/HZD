"""Ensemble rain forecasts through Open-Meteo's Ensemble API (Stage 33). No account needed.

python -m pipelines.sources.ensemble                    every pack, the latest run of each model
python -m pipelines.sources.ensemble --region mumbai    one pack
python -m pipelines.ingest --region mumbai --source ensemble     the same, through the ingest CLI

ECMWF IFS ENS (0.25 degree, control + 50 members) and NCEP GEFS (0.25 degree, control + 30
members), hourly rain for 7 days at every query cell (H3 res 5) of the pack. Each member's rain
is summed into IMD days (the 24 hours ending 03:00 UTC on the day) and stored in
`forecast_member_days`; only days whose whole window starts at or after the run's start are kept,
so a stored value is what the run said before the day began.

**Open-Meteo keeps no archive of past ensemble runs** (checked 2026-12-08: the Single Runs and
Previous Runs APIs answer "not available" or empty for every ensemble model back to 2024). A
day that is not fetched is lost, so this has to run every day: once after about 08:00 UTC
(13:30 IST), when ECMWF's 00 UTC run is out, is enough. Which run the answer came from is read
from the model's meta.json before and after the request; if a new run arrived in between, the
request is made again.

Raw: raw/ensemble/YYYY/MM/DD/<model>_<pack>_<HH>Z.json (run date and hour), once per run.
Rain 0-300 mm/h; a value outside that is dropped and counted. A day with a missing hour is not
stored.
"""

import argparse
import json
import re
import sys
from datetime import UTC, date, datetime, timedelta

from pipelines import catalog, series, store
from regions import build

NAME = "ensemble"
TITLE = "Open-Meteo Ensemble API: ECMWF IFS ENS and NCEP GEFS, 0.25 degree"
URL = "https://ensemble-api.open-meteo.com/v1/ensemble"
META = "https://ensemble-api.open-meteo.com/data/{}/static/meta.json"
LICENCE = (
    "CC BY 4.0 (Open-Meteo); free tier for non-commercial use; ECMWF open data CC BY 4.0; "
    "NOAA GEFS public domain"
)
CITATION = "Open-Meteo.com Ensemble API; ECMWF IFS ENS (CC BY 4.0); NOAA NCEP GEFS"
MODELS = {  # API model -> (meta.json name, members including the control)
    "ecmwf_ifs025": ("ecmwf_ifs025_ensemble", 51),
    "ncep_gefs025": ("ncep_gefs025", 31),
}
DAYS = 7
MAX_MM_H = 300.0
DAY_END_UTC = 3  # IMD's day ends at 03:00 UTC (08:30 IST)


def run_time(model: str) -> datetime:
    """Start of the run the API serves now (meta.json last_run_initialisation_time)."""
    resp = store.http_get(META.format(MODELS[model][0]), timeout=60)
    return datetime.fromtimestamp(resp.json()["last_run_initialisation_time"], UTC)


def raw_name(model: str, pack_name: str, run: datetime) -> str:
    return f"{model}_{pack_name}_{run:%H}Z.json"


def fetch(model: str, pack_name: str, cells: dict) -> tuple:
    """(raw path, run time) of the latest run, downloaded once per run."""
    for _ in range(3):
        run = run_time(model)
        path = store.raw_dir(NAME, run.date()) / raw_name(model, pack_name, run)
        if path.exists():
            return path, run
        resp = store.http_get(
            URL,
            params={
                "latitude": ",".join(f"{lat:.4f}" for lat, _ in cells.values()),
                "longitude": ",".join(f"{lon:.4f}" for _, lon in cells.values()),
                "models": model,
                "hourly": "precipitation",
                "forecast_days": DAYS,
                "timezone": "GMT",
            },
            timeout=180,
        )
        if run_time(model) == run:  # the answer is from this run
            url = re.sub(r"\?.*", "", resp.url)
            return store.write_raw(NAME, run.date(), path.name, resp.content, url), run
    raise RuntimeError(f"{model}: a new run kept arriving during the download")


def member_of(key: str) -> int | None:
    """'precipitation' -> 0 (control), 'precipitation_member07' -> 7, others None."""
    if key == "precipitation":
        return 0
    m = re.fullmatch(r"precipitation_member(\d+)", key)
    return int(m.group(1)) if m else None


def imd_day(t: datetime) -> date:
    """The IMD day an hourly value belongs to; the value at `t` is the hour ending at `t`."""
    return (t - timedelta(hours=DAY_END_UTC, microseconds=1)).date() + timedelta(days=1)


def parse(payload, cell_ids: list[str], model: str, run: datetime) -> tuple[list[dict], int]:
    """Open-Meteo JSON (one object per location, in request order) -> member-day rows (pure)."""
    points = payload if isinstance(payload, list) else [payload]
    if len(points) != len(cell_ids):
        raise ValueError(f"{len(points)} locations in the answer, {len(cell_ids)} asked")
    rows, dropped = [], 0
    for cell, point in zip(cell_ids, points, strict=True):
        if point.get("utc_offset_seconds", 0) != 0:
            raise ValueError("answer is not in UTC")
        hourly = point["hourly"]
        times = [datetime.fromisoformat(s).replace(tzinfo=UTC) for s in hourly["time"]]
        for key, values in hourly.items():
            member = member_of(key)
            if member is None:
                continue
            sums: dict[date, list] = {}
            for t, v in zip(times, values, strict=True):
                if v is not None and not 0 <= v <= MAX_MM_H:
                    dropped += 1
                    v = None
                sums.setdefault(imd_day(t), []).append(v)
            for day, vals in sums.items():
                start = datetime(day.year, day.month, day.day, DAY_END_UTC, tzinfo=UTC)
                start -= timedelta(days=1)
                if start < run or len(vals) != 24 or any(v is None for v in vals):
                    continue
                rows.append({"model": model, "run_time": run, "member": member,
                             "query_cell": cell, "day": day,
                             "rain_mm": round(sum(vals), 2)})  # fmt: skip
    return rows, dropped


def ingest(pack, engine, models=tuple(MODELS)) -> dict:
    build.set_query_cells(pack.name)
    cells = build.query_cells(pack.name)
    ids = list(cells)
    files, out = [], {"query_cells": len(ids)}
    for model in models:
        path, run = fetch(model, pack.name, cells)
        files.append(path)
        rows, bad = parse(json.loads(path.read_text(encoding="utf-8")), ids, model, run)
        series.upsert(engine, "forecast_member_days", rows)
        members = len({r["member"] for r in rows})
        days = sorted({r["day"] for r in rows})
        out[model] = {"run": f"{run:%Y-%m-%d %H}Z", "members": members, "rows": len(rows),
                      "days": f"{days[0]}..{days[-1]}" if days else "none",
                      "dropped_values": bad}  # fmt: skip
    catalog.record(
        NAME, title=TITLE, url=URL, licence=LICENCE, citation=CITATION,
        date_range="runs held: see files (collected daily from 2026-12-08; no archive exists)",
        variables=["rain per member (mm per IMD day, from hourly)", f"{DAYS} days ahead"],
        files=files, region=pack.name,
    )  # fmt: skip
    return out


def main(argv: list[str] | None = None) -> int:
    import regions
    from api.db import engine, init_db

    parser = argparse.ArgumentParser(prog="python -m pipelines.sources.ensemble",
                                     description=__doc__.splitlines()[0])  # fmt: skip
    parser.add_argument("--region", choices=regions.names(), help="default: every pack")
    args = parser.parse_args(argv)
    init_db()
    for name in [args.region] if args.region else regions.names():
        print(f"{name}: {ingest(regions.load(name), engine)}", flush=True)
    catalog.render_data_log()
    return 0


if __name__ == "__main__":
    sys.exit(main())

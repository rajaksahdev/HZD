"""Archived forecasts from one model run, through Open-Meteo's Single Runs API (Stage 27a).

python -m pipelines.ingest --region mumbai --source single_runs --start 2024-07-29 --end 2024-07-30

For each day in --start..--end, the 00 UTC run of each model in MODELS, 5 days ahead, hourly
rain and 2 m temperature at the pack's query cells (H3 res 5). This is what a forecaster had on
that morning, the input of the replays (Stage 29); Sikkim 2023 and Wayanad 2024 are fetched when
their packs exist. No account needed.

How far back runs go (checked 2026-12-05, first of each month from 2024-01): `ecmwf_ifs`
(9 km) from 2024-05; `ecmwf_ifs025`, `gfs_global` and `icon_global` only from 2026-05. So
Wayanad (30 Jul 2024) has ECMWF runs, Sikkim (4 Oct 2023) has none.

Raw: raw/single_runs/YYYY/MM/DD/<model>_<pack>_00Z_5d.json, once per run (two 3-day files from
Stage 27a keep their older name). A run the API does not
have (HTTP 400 "not available") is "no data". Times are UTC; the run hour itself has no rain
value (rain is the sum over the hour before). Rain 0-300 mm/h and temperature -60 to 55 degC.
"""

import json
import re
import time
from datetime import UTC, date, datetime, timedelta

import requests

from pipelines import catalog, series, store
from regions import build

NAME = "single_runs"
TITLE = "Open-Meteo Single Runs API (archived model runs)"
URL = "https://single-runs-api.open-meteo.com/v1/forecast"
LICENCE = "CC BY 4.0 (Open-Meteo); free tier for non-commercial use; model data per provider"
CITATION = "Open-Meteo.com; ECMWF IFS (CC BY 4.0)"
MODELS = ("ecmwf_ifs",)
FIRST_RUN = {"ecmwf_ifs": date(2024, 5, 1), "ecmwf_ifs025": date(2026, 5, 1),
             "gfs_global": date(2026, 5, 1), "icon_global": date(2026, 5, 1)}  # fmt: skip
DAYS_AHEAD = 5  # 3 until Stage 29a; a 2-day lead needs more than 3 days of run
LIMITS = {"precipitation": ("precip_mm", 0.0, 300.0), "temperature_2m": ("temp_c", -60.0, 55.0)}


WAIT_429 = 600  # seconds to wait when Open-Meteo's hourly limit is hit (as era5)
TRIES_429 = 8


def raw_name(model: str, pack_name: str, sample: int | None = None) -> str:
    tag = f"_s{sample}" if sample else ""
    return f"{model}_{pack_name}_00Z_{DAYS_AHEAD}d{tag}.json"


def sample_cells(pack_name: str, n: int | None, engine=None) -> dict[str, tuple[float, float]]:
    """At most n of the pack's query cells, for long runs of days (Stage 33: Open-Meteo counts
    every location as a call). Cells with the most labelled event days (any year) come first,
    then cells as far as possible from those already chosen; ties by cell id. n=None: all."""
    import h3
    from sqlalchemy import text

    cells = build.query_cells(pack_name)
    if n is None or len(cells) <= n:
        return cells
    counts: dict[str, int] = {}
    if engine is not None:
        sql = text(
            "SELECT coalesce(c.query_cell, CASE WHEN ec.res = 5 THEN ec.cell_id END) AS q, "
            "count(DISTINCT e.day) FROM events e JOIN event_cells ec USING (event_id) "
            "LEFT JOIN cells c ON c.cell_id = ec.cell_id AND ec.res = 8 "
            "WHERE e.region_id = :r AND e.label = 1 GROUP BY 1"
        )
        with engine.connect() as conn:
            counts = {q: k for q, k in conn.execute(sql, {"r": pack_name}) if q in cells}
    chosen = sorted(counts, key=lambda q: (-counts[q], q))[:n]
    if not chosen:  # no labels: start from the cell nearest the pack's centre
        lat0 = sum(v[0] for v in cells.values()) / len(cells)
        lon0 = sum(v[1] for v in cells.values()) / len(cells)
        chosen = [min(cells, key=lambda q: ((cells[q][0] - lat0) ** 2
                                            + (cells[q][1] - lon0) ** 2, q))]  # fmt: skip
    while len(chosen) < n:
        rest = [q for q in sorted(cells) if q not in chosen]
        far = max(rest, key=lambda q: min(h3.grid_distance(q, c) for c in chosen))
        chosen.append(far)
    return {q: cells[q] for q in sorted(chosen)}


def _get(params: dict):
    for attempt in range(TRIES_429):
        try:
            return store.http_get(URL, params=params, timeout=120)
        except RuntimeError as exc:  # http_get gave up; on the hourly limit, wait longer
            if "429" not in str(exc) or attempt == TRIES_429 - 1:
                raise
            print(f"single_runs: Open-Meteo limit reached, waiting {WAIT_429 // 60} min",
                  flush=True)  # fmt: skip
            time.sleep(WAIT_429)
    raise AssertionError("unreachable")


def fetch(model: str, pack_name: str, cells: dict, run: date, sample: int | None = None):
    """The run's raw file, downloaded once; None when the API does not have that run."""
    path = store.raw_dir(NAME, run) / raw_name(model, pack_name, sample)
    if path.exists():
        return path
    params = {
        "latitude": ",".join(f"{lat:.4f}" for lat, _ in cells.values()),
        "longitude": ",".join(f"{lon:.4f}" for _, lon in cells.values()),
        "models": model,
        "run": f"{run:%Y-%m-%d}T00:00",
        "hourly": ",".join(LIMITS),
        "forecast_days": DAYS_AHEAD,
        "timezone": "GMT",
    }
    try:
        resp = _get(params)
    except requests.HTTPError as exc:
        if getattr(exc.response, "status_code", None) == 400:
            return None  # "The requested model run is not available"
        raise
    return store.write_raw(NAME, run, path.name, resp.content, re.sub(r"\?.*", "", resp.url))


def parse(payload, cell_ids: list[str], model: str, run: date) -> tuple[list[dict], int]:
    points = payload if isinstance(payload, list) else [payload]
    if len(points) != len(cell_ids):
        raise ValueError(f"{len(points)} locations in the answer, {len(cell_ids)} asked")
    run_time = datetime(run.year, run.month, run.day, tzinfo=UTC)
    rows, dropped = [], 0
    for cell, point in zip(cell_ids, points, strict=True):
        if point.get("utc_offset_seconds", 0) != 0:
            raise ValueError("answer is not in UTC")
        hourly = point["hourly"]
        for i, stamp in enumerate(hourly["time"]):
            row = {"model": model, "run_time": run_time, "query_cell": cell,
                   "valid_time": datetime.fromisoformat(stamp).replace(tzinfo=UTC)}  # fmt: skip
            for name, (col, low, high) in LIMITS.items():
                v = hourly.get(name, [None] * len(hourly["time"]))[i]
                if v is not None and not low <= v <= high:
                    dropped += 1
                    v = None
                row[col] = v
            rows.append(row)
    return rows, dropped


def ingest(pack, engine, start: date, end: date, models=MODELS, sample: int | None = None) -> dict:
    """sample=n: only n query cells (sample_cells), kept in their own raw file; a day whose
    full-pack file is already held is read from that instead."""
    build.set_query_cells(pack.name)
    all_cells = build.query_cells(pack.name)
    use_sample = sample and sample < len(all_cells)
    cells = sample_cells(pack.name, sample, engine) if use_sample else all_cells
    files, missing, rows_n, dropped = [], [], 0, 0
    day = start
    while day <= end:
        for model in models:
            if day < FIRST_RUN[model]:
                missing.append(f"{model} {day}")
                continue
            full = store.raw_dir(NAME, day) / raw_name(model, pack.name)
            whole = full.exists() or cells is all_cells
            use, tag = (all_cells, None) if whole else (cells, sample)
            path = fetch(model, pack.name, use, day, tag)
            if path is None:
                missing.append(f"{model} {day}")
                continue
            files.append(path)
            ids = list(use)
            rows, bad = parse(json.loads(path.read_text(encoding="utf-8")), ids, model, day)
            rows_n += series.upsert(engine, "forecast_runs", rows)
            dropped += bad
        day += timedelta(days=1)
    if files:
        catalog.record(
            NAME, title=TITLE, url=URL, licence=LICENCE, citation=CITATION,
            date_range="00 UTC runs held: see files; ecmwf_ifs available from 2024-05",
            variables=["rain (mm per hour)", "temperature at 2 m (degC)", "5 days ahead"],
            files=files, region=pack.name,
        )  # fmt: skip
    out = {"query_cells": len(cells), "runs": len(files), "rows": rows_n, "dropped_values": dropped}
    if missing:
        out["not_available"] = missing
    return out

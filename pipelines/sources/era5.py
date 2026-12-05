"""ERA5 hourly reanalysis through Open-Meteo's archive API (Stage 27a). No account needed.

python -m pipelines.ingest --region mumbai --source era5 --start 2024-06-01 --end 2024-09-30
python -m pipelines.ingest --region mumbai --source era5 --start 2024-07-01 --end 2024-07-31 --cost

Hourly rain, 2 m temperature, 2 m relative humidity and 10 m wind (m/s) at the centre of each
query cell (H3 res 5) of the pack; the res-7/8 cells read them through `cells.query_cell`.
ERA5 is about 25 km (0.25 degree), from 1940, published about 5 days behind. Its rain is a
model's, not a gauge's: smooth, and weak on short cloudbursts (said in the model cards).

Requested a calendar month at a time for all of a pack's query cells, saved once as
raw/era5/YYYY/MM/01/era5_<pack>_YYYYMM.json, and reused after that. Whole months are loaded,
even when --start/--end cut one. A month that ERA5 has not
finished yet is skipped ("no data"). Times are UTC; precipitation is the sum over the hour that
ends at the stated time.

Limits drop impossible values (counted): rain 0-300 mm/h, temperature -60 to 55 degC (the
Uttarakhand pack reaches 7,800 m, so qc.SPECS's 0 degC floor for Mumbai does not apply),
humidity 0-100 %, wind 0-75 m/s.

Open-Meteo counts a request as locations x max(1, variables / 10) x max(1, days / 14) calls;
the free tier allows about 10,000 a day and 5,000 an hour. A 429 waits and tries again.
"""

import calendar
import json
import re
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from api.config import settings
from pipelines import catalog, series, store
from regions import build

NAME = "era5"
TITLE = "ERA5 hourly reanalysis via the Open-Meteo archive API"
URL = "https://archive-api.open-meteo.com/v1/archive"
LICENCE = (
    "CC BY 4.0 (Open-Meteo data); ERA5: Copernicus Climate Change Service licence, attribution "
    "required. Open-Meteo free tier is for non-commercial use"
)
CITATION = (
    "Hersbach et al. (2023), ERA5 hourly data on single levels, Copernicus Climate Change "
    "Service (C3S) Climate Data Store; via Open-Meteo.com (Zippenfeld, 2023)"
)
VARIABLES = {  # API name -> (column, low, high)
    "precipitation": ("precip_mm", 0.0, 300.0),
    "temperature_2m": ("temp_c", -60.0, 55.0),
    "relative_humidity_2m": ("rh_pct", 0.0, 100.0),
    "wind_speed_10m": ("wind_ms", 0.0, 75.0),
}
LAG_DAYS = 6  # ERA5 is final about 5 days after real time
WAIT_429 = 600  # seconds to wait when the hourly limit is hit
TRIES_429 = 6


def weight(locations: int, days: int, variables: int = len(VARIABLES)) -> float:
    """Open-Meteo's call count for one request."""
    return locations * max(1.0, variables / 10) * max(1.0, days / 14)


def months(start: date, end: date) -> list[tuple[date, date]]:
    out, d = [], start.replace(day=1)
    while d <= end:
        last = d.replace(day=calendar.monthrange(d.year, d.month)[1])
        out.append((d, last))
        d = last + timedelta(days=1)
    return out


def raw_path(pack_name: str, first: date) -> Path:
    return store.raw_dir(NAME, first) / f"era5_{pack_name}_{first:%Y%m}.json"


def _get(params: dict):
    for attempt in range(TRIES_429):
        try:
            return store.http_get(URL, params=params, timeout=180)
        except RuntimeError as exc:  # http_get gave up; on the hourly limit, wait longer
            if "429" not in str(exc) or attempt == TRIES_429 - 1:
                raise
            print(f"era5: Open-Meteo limit reached, waiting {WAIT_429 // 60} min", flush=True)
            time.sleep(WAIT_429)
    raise AssertionError("unreachable")


def fetch(pack_name: str, cells: dict[str, tuple[float, float]], first: date, last: date):
    """The month's raw file, downloaded once. None when ERA5 has not finished the month."""
    path = raw_path(pack_name, first)
    if path.exists():
        return path
    if last > datetime.now(UTC).date() - timedelta(days=LAG_DAYS):
        return None
    lats = ",".join(f"{lat:.4f}" for lat, _ in cells.values())
    lons = ",".join(f"{lon:.4f}" for _, lon in cells.values())
    resp = _get(
        {
            "latitude": lats,
            "longitude": lons,
            "start_date": first.isoformat(),
            "end_date": last.isoformat(),
            "hourly": ",".join(VARIABLES),
            "models": "era5",
            "wind_speed_unit": "ms",
            "timezone": "GMT",
        }
    )
    # the URL holds only cell centres; keep it short in the manifest
    return store.write_raw(NAME, first, path.name, resp.content, re.sub(r"\?.*", "", resp.url))


def parse(payload, cell_ids: list[str]) -> tuple[list[dict], int]:
    """Open-Meteo JSON (one object per location, in request order) -> rows, dropped count."""
    points = payload if isinstance(payload, list) else [payload]
    if len(points) != len(cell_ids):
        raise ValueError(f"{len(points)} locations in the answer, {len(cell_ids)} asked")
    rows, dropped = [], 0
    for cell, point in zip(cell_ids, points, strict=True):
        if point.get("utc_offset_seconds", 0) != 0:
            raise ValueError("answer is not in UTC")
        hourly = point["hourly"]
        for i, stamp in enumerate(hourly["time"]):
            row = {
                "source": NAME,
                "query_cell": cell,
                "time": datetime.fromisoformat(stamp).replace(tzinfo=UTC),
            }
            for name, (col, low, high) in VARIABLES.items():
                v = hourly.get(name, [None] * len(hourly["time"]))[i]
                if v is not None and not low <= v <= high:
                    dropped += 1
                    v = None
                row[col] = v
            rows.append(row)
    return rows, dropped


def ingest(pack, engine, start: date, end: date, cost_only: bool = False) -> dict:
    build.set_query_cells(pack.name)
    cells = build.query_cells(pack.name)
    ids = list(cells)
    spans = months(start, end)
    if cost_only:
        spans = spans[:1]
    files, cached, missing, rows_n, dropped, calls = [], 0, [], 0, 0, 0.0
    started = time.monotonic()
    for first, last in spans:
        had = raw_path(pack.name, first).exists()
        path = fetch(pack.name, cells, first, last)
        if path is None:
            missing.append(f"{first:%Y-%m}")
            continue
        if had:
            cached += 1
        else:
            calls += weight(len(ids), (last - first).days + 1)
        files.append(path)
        rows, bad = parse(json.loads(path.read_text(encoding="utf-8")), ids)
        rows_n += series.upsert(engine, "weather_hourly", rows)
        dropped += bad
    if files:
        catalog.record(
            NAME, title=TITLE, url=URL, licence=LICENCE, citation=CITATION,
            date_range=_held_range(), variables=[
                "rain (mm per hour)", "temperature at 2 m (degC)",
                "relative humidity at 2 m (%)", "wind speed at 10 m (m/s)",
            ], files=files, region=pack.name,
        )  # fmt: skip
    out = {
        "query_cells": len(ids),
        "months": len(spans),
        "downloaded": len(files) - cached,
        "cached": cached,
        "rows": rows_n,
        "dropped_values": dropped,
        "calls_estimate": round(calls),
        "seconds": round(time.monotonic() - started),
    }
    if missing:
        out["not_published"] = missing
    return out


def _held_range() -> str:
    """The months on disk for any pack, as 'YYYY-MM to YYYY-MM (N months)'."""
    found = sorted(
        m.group(1)
        for p in settings.raw_dir.glob(f"{NAME}/*/*/*/era5_*.json")
        if (m := re.search(r"_(\d{6})\.json$", p.name))
    )
    if not found:
        return "none yet"
    fmt = lambda s: f"{s[:4]}-{s[4:]}"  # noqa: E731
    return f"{fmt(found[0])} to {fmt(found[-1])} ({len(set(found))} months, hourly)"

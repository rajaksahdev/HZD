"""IMD gridded daily rainfall (0.25 degree) on a region pack's query cells (Stage 27a).

python -m pipelines.ingest --region uttarakhand_alaknanda --source imd
    --start 2000-01-01 --end 2025-12-31          (one command, split here to fit)

The yearly files come through pipelines/sources/imd.py (imdlib, imdpune.gov.in, no account),
which keeps them in raw/imd/yearly/rain/YYYY.grd and logs each download. Finished years only:
the current year's real-time files are a live feed, not history.

Each query cell (H3 res 5) takes the rain of the nearest IMD grid point that has data (IMD
marks sea and points outside India -999). IMD's day ends at 03:00 UTC (08:30 IST) on `day`.
Values above 1,200 mm/day (qc.SPECS) or below 0 are dropped and counted.
"""

import contextlib
import io
from datetime import UTC, date, datetime, timedelta

import imdlib
import numpy as np

from pipelines import catalog, series
from pipelines.sources import imd
from regions import build

NAME = "imd"
TITLE = "IMD gridded daily rainfall, 0.25 degree"
URL = "https://www.imdpune.gov.in/cmpg/Griddata/Rainfall_25_NetCDF.html"
LICENCE = "IMD data supply policy; free for research and education, attribution required (confirm)"
CITATION = (
    "Pai et al. (2014), Development of a new high spatial resolution (0.25 x 0.25 degree) long "
    "period (1901-2010) daily gridded rainfall data set over India, Mausam 65(1)"
)
MAX_MM = 1200.0


def year_file(year: int):
    return imd.YEARLY / "rain" / f"{year}.grd"


def open_year(year: int):
    with contextlib.redirect_stdout(io.StringIO()):
        obj = imdlib.open_data("rain", year, year, "yearwise", str(imd.YEARLY))
        return obj.get_xarray()["rain"]


def nearest_points(lats, lons, valid: np.ndarray, cells: dict[str, tuple[float, float]]):
    """cell -> (lat index, lon index) of the nearest grid point with data (pure)."""
    jj, ii = np.nonzero(valid)
    out = {}
    for cell, (lat, lon) in cells.items():
        d2 = (lats[jj] - lat) ** 2 + ((lons[ii] - lon) * np.cos(np.radians(lat))) ** 2
        k = int(np.argmin(d2))
        out[cell] = (int(jj[k]), int(ii[k]))
    return out


def sample(rain, cells: dict[str, tuple[float, float]], start: date, end: date, source=NAME):
    """A year's DataArray (time, lat, lon; -999 missing) -> rows for days in [start, end]."""
    rain = rain.transpose("time", "lat", "lon")
    values = rain.values.astype("float64")
    values[values < -900] = np.nan
    valid = np.isfinite(values).any(axis=0)
    where = nearest_points(rain["lat"].values, rain["lon"].values, valid, cells)
    days = rain["time"].values.astype("datetime64[D]").astype(object)
    rows, dropped = [], 0
    for t, day in enumerate(days):
        if not start <= day <= end:
            continue
        for cell, (j, i) in where.items():
            v = values[t, j, i]
            if np.isfinite(v) and not 0 <= v <= MAX_MM:
                dropped += 1
                v = np.nan
            rows.append(
                {"source": source, "query_cell": cell, "day": day,
                 "rain_mm": float(v) if np.isfinite(v) else None}
            )  # fmt: skip
    return rows, dropped


def ingest(pack, engine, start: date, end: date) -> dict:
    if pack.country != "IND":  # the nearest grid point would be an Indian one (Stage 30b)
        raise ValueError(f"IMD's grid covers India only; {pack.name} is in {pack.country}")
    build.set_query_cells(pack.name)
    cells = build.query_cells(pack.name)
    this_year = datetime.now(UTC).year
    files, rows_n, dropped, downloaded, skipped = [], 0, 0, [], []
    for year in range(start.year, end.year + 1):
        if year >= this_year:
            skipped.append(year)
            continue
        if imd.fetch(date(year, 1, 1)):
            downloaded.append(year)
        if not year_file(year).exists():
            skipped.append(year)
            continue
        files.append(year_file(year))
        rows, bad = sample(open_year(year), cells, start, end)
        rows_n += series.upsert(engine, "rain_daily", rows)
        dropped += bad
    if files:
        catalog.record(
            NAME, title=TITLE, url=URL, licence=LICENCE, citation=CITATION,
            date_range=_held_range(), variables=["rain (mm per day, ending 03:00 UTC)"],
            files=files,
        )  # fmt: skip
    out = {"query_cells": len(cells), "years": len(files), "downloaded": downloaded,
           "rows": rows_n, "dropped_values": dropped}  # fmt: skip
    if skipped:
        out["not_available"] = skipped
    return out


def _held_range() -> str:
    years = sorted(int(p.stem) for p in (imd.YEARLY / "rain").glob("*.grd") if p.stem.isdigit())
    if not years:
        return "none yet"
    gaps = sorted(set(range(years[0], years[-1] + 1)) - set(years))
    note = f", missing {', '.join(map(str, gaps))}" if gaps else ""
    return f"{years[0]}-{years[-1]} daily{note}"


# --- Real-time files (Stage 33) --------------------------------------------------------------

RT_NAME = "imd_rt"
RT_TITLE = "IMD real-time gridded daily rainfall, 0.25 degree (preliminary)"


def ingest_realtime(pack, engine, start: date, end: date) -> dict:
    """The current year's days from IMD's real-time daily files, stored as source `imd_rt`.

    Real-time grids use the stations reported that morning: fewer gauges than the finished
    yearly file, which replaces them once IMD publishes it. Stage 33 uses them as the observed
    rain of the 2026 monsoon, the one season after the frozen test set.
    """
    if pack.country != "IND":
        raise ValueError(f"IMD's grid covers India only; {pack.name} is in {pack.country}")
    build.set_query_cells(pack.name)
    cells = build.query_cells(pack.name)
    files, rows_n, dropped, missing = [], 0, 0, []
    day = start
    while day <= end:
        if day.year < datetime.now(UTC).year:
            missing.append(f"{day} (finished year: use --source imd)")
        else:
            imd.fetch(day)
            ds = imd._open(day)
            if ds is None:
                missing.append(str(day))
            else:
                rows, bad = sample(ds["rain"], cells, day, day, source=RT_NAME)
                rows_n += series.upsert(engine, "rain_daily", rows)
                dropped += bad
                files += sorted(imd.REALTIME.glob(f"*{day:%y_%m_%d}*"))
        day += timedelta(days=1)
    if files:
        catalog.record(
            RT_NAME, title=RT_TITLE, url=URL, licence=LICENCE, citation=CITATION,
            date_range="current-year days held: see files",
            variables=["rain (mm per day, ending 03:00 UTC), preliminary"], files=files,
        )  # fmt: skip
    out = {"query_cells": len(cells), "days": len(files), "rows": rows_n, "dropped_values": dropped}
    if missing:
        out["not_available"] = missing
    return out

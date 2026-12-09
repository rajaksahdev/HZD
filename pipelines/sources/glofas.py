"""GloFAS daily river discharge from the Copernicus Early Warning Data Store (Stage 27a).

python -m pipelines.ingest --region uttarakhand_alaknanda --source glofas
    --start 2013-06-01 --end 2013-06-30          (one command, split here to fit)

BLOCKED until `EWDS_API_KEY` is in .env (register at ewds.climate.copernicus.eu, accept the
GloFAS licence on the dataset page; docs/NEEDS_FROM_ME.md item 1). Without it, `ingest` says
so and makes no request. Live download checked on 2026-12-09 (Alaknanda, June 2013) after
EWDS renamed the request fields (hyear/hmonth/hday -> year/month/day, new `timespan`) and the
variable (`dis24` -> `avg_dis`); files in the old name still load.

Dataset `cems-glofas-historical` (GloFAS v4.0 LISFLOOD reanalysis, consolidated, 0.05 degree,
1979 to near real time), variable `average_river_discharge_in_the_last_24_hours` (`avg_dis`, m3/s,
timespan `time_mean`, the 24 h ending at 00 UTC on the stated day). One request per month,
cropped to the pack bbox, saved once as raw/glofas/YYYY/MM/01/glofas_<pack>_YYYYMM.nc.

Each query cell (H3 res 5) keeps the largest discharge among the grid points inside it: the
main river through the cell. Negative and nodata values are dropped and counted.
"""

import calendar
import os
from datetime import date
from pathlib import Path

import numpy as np
import shapely
import xarray as xr

from pipelines import catalog, series, store
from regions import build

NAME = "glofas"
TITLE = "GloFAS v4.0 historical river discharge (CEMS, Copernicus EWDS)"
URL = "https://ewds.climate.copernicus.eu/api"
DATASET = "cems-glofas-historical"
LICENCE = "Copernicus licence (free, attribution); accept the GloFAS licence on the EWDS page"
CITATION = "Copernicus Emergency Management Service, GloFAS v4.0 historical reanalysis"
VARIABLE = "avg_dis"
OLD_VARIABLES = ("dis24",)  # the name before the EWDS change (2026)
KEY_ENV = "EWDS_API_KEY"


def blocked() -> str | None:
    """What is missing, or None when the source can run."""
    return None if os.getenv(KEY_ENV) else f"{KEY_ENV} is not set in .env"


def request(pack, year: int, month: int) -> dict:
    days = calendar.monthrange(year, month)[1]
    min_lon, min_lat, max_lon, max_lat = pack.bbox
    return {
        "system_version": ["version_4_0"],
        "hydrological_model": ["lisflood"],
        "product_type": ["consolidated"],
        "variable": ["average_river_discharge_in_the_last_24_hours"],
        "timespan": ["time_mean"],
        "year": [str(year)],
        "month": [f"{month:02d}"],
        "day": [f"{d:02d}" for d in range(1, days + 1)],
        "data_format": "netcdf",
        "download_format": "unarchived",
        "area": [max_lat, min_lon, min_lat, max_lon],  # N, W, S, E
    }


def raw_path(pack_name: str, first: date) -> Path:
    return store.raw_dir(NAME, first) / f"glofas_{pack_name}_{first:%Y%m}.nc"


def fetch(pack, first: date) -> Path:
    path = raw_path(pack.name, first)
    if path.exists():
        return path
    import cdsapi

    client = cdsapi.Client(url=URL, key=os.environ[KEY_ENV], quiet=True)
    tmp = path.with_suffix(".part")
    path.parent.mkdir(parents=True, exist_ok=True)
    client.retrieve(DATASET, request(pack, first.year, first.month), str(tmp))
    tmp.replace(path)
    store.log_download(NAME, first, path, f"{URL} {DATASET}")
    return path


def per_cell(ds: xr.Dataset, cells: list[str]) -> tuple[list[dict], int]:
    """A GloFAS NetCDF (avg_dis over time, latitude, longitude) -> rows per query cell (pure)."""
    name = next((v for v in (VARIABLE, *OLD_VARIABLES) if v in ds), VARIABLE)
    da = ds[name]
    tdim = "valid_time" if "valid_time" in da.dims else "time"
    values = da.transpose(tdim, "latitude", "longitude").values.astype("float64")
    dropped = int((np.isfinite(values) & (values < 0)).sum())
    values[~np.isfinite(values) | (values < 0)] = np.nan
    lon2, lat2 = np.meshgrid(da["longitude"].values, da["latitude"].values)
    days = da[tdim].values.astype("datetime64[D]").astype(object)
    rows = []
    for cell in cells:
        inside = shapely.contains_xy(build.cell_polygon(cell), lon2, lat2)
        series_ = values[:, inside]  # time x points in the cell
        for t, day in enumerate(days):
            ok = series_[t][np.isfinite(series_[t])]
            rows.append({"source": NAME, "query_cell": cell, "day": day,
                         "discharge_m3s": float(ok.max()) if ok.size else None})  # fmt: skip
    return rows, dropped


def ingest(pack, engine, start: date, end: date) -> dict:
    why = blocked()
    if why:
        return {"blocked": why, "requests": 0}
    build.set_query_cells(pack.name)
    cells = list(build.query_cells(pack.name))
    files, rows_n, dropped = [], 0, 0
    first = start.replace(day=1)
    while first <= end:
        path = fetch(pack, first)
        files.append(path)
        with xr.open_dataset(path) as ds:
            rows, bad = per_cell(ds.load(), cells)
        rows_n += series.upsert(engine, "river_discharge", rows)
        dropped += bad
        first = date(first.year + first.month // 12, first.month % 12 + 1, 1)
    catalog.record(
        NAME, title=TITLE, url=URL, licence=LICENCE, citation=CITATION,
        date_range="months held: see files", variables=["river discharge (m3/s, daily)"],
        files=files, region=pack.name,
    )  # fmt: skip
    return {"query_cells": len(cells), "months": len(files), "rows": rows_n,
            "dropped_values": dropped}  # fmt: skip

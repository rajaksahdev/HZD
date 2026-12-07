"""NASA GPM IMERG daily rain, 0.1 degree, worldwide (Stage 30b).

python -m pipelines.ingest --region nepal_bagmati --source imerg --start 2024-09-20 --end 2024-09-30

Satellite rain from GPM IMERG V07, through NASA Earthdata with `earthaccess`: the Final Run
(GPM_3IMERGDF, gauge-adjusted, about 3.5 months behind) and, for days it does not hold yet, the
Late Run (GPM_3IMERGDL, about 14 hours behind). Unlike IMD it covers Nepal, and at 10 km it
sees more of a cloudburst than ERA5's 25 km.

BLOCKED without an Earthdata login: EARTHDATA_TOKEN (or EARTHDATA_USERNAME and
EARTHDATA_PASSWORD) in .env (docs/NEEDS_FROM_ME.md, item 14). Nothing is fetched without one.

Each daily global file is downloaded to a temporary folder, cut to the pack's bbox, and only the
cut is kept in the raw zone (logged with its SHA-256), as WorldPop keeps its windows.
rain_daily rows: source 'imerg' (Final) or 'imerg_late' (Late), the value at the 0.1 degree
pixel nearest each res-5 query cell's centre. **An IMERG day is a UTC day** (05:30 to 05:30
IST next day), not IMD's day ending 08:30 IST: the two are never mixed in one sum.
"""

import os
import tempfile
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np

from pipelines import catalog, series, store
from regions import build

NAME = "imerg"
PRODUCTS = {"imerg": "GPM_3IMERGDF", "imerg_late": "GPM_3IMERGDL"}  # rain_daily source -> NASA
VERSION = "07"
MAX_MM = 1500.0
URL = "https://disc.gsfc.nasa.gov/datasets/GPM_3IMERGDF_07/summary"
TITLE = "NASA GPM IMERG V07 daily precipitation, 0.1 degree (Final and Late Run)"
LICENCE = "NASA open data, no restrictions; cite the dataset"
CITATION = (
    "Huffman, G.J., E.F. Stocker, D.T. Bolvin, E.J. Nelkin, J. Tan (2023), GPM IMERG Final "
    "Precipitation L3 1 day 0.1 degree x 0.1 degree V07, GES DISC, doi:10.5067/GPM/IMERGDF/DAY/07"
)
BLOCKED = "EARTHDATA_TOKEN (or EARTHDATA_USERNAME + EARTHDATA_PASSWORD) in .env, NEEDS_FROM_ME 14"


def credentials() -> bool:
    """Whether an Earthdata login is configured (values are never read here or printed)."""
    return bool(os.getenv("EARTHDATA_TOKEN")) or bool(
        os.getenv("EARTHDATA_USERNAME") and os.getenv("EARTHDATA_PASSWORD")
    )


def cut(ds, bbox, pad: float = 0.1):
    """The `precipitation` field (mm/day) inside bbox + pad, as a (lat, lon) DataArray."""
    min_lon, min_lat, max_lon, max_lat = bbox
    rain = ds["precipitation"]
    if "time" in rain.dims:
        rain = rain.isel(time=0)
    rain = rain.sel(
        lon=slice(min_lon - pad, max_lon + pad), lat=slice(min_lat - pad, max_lat + pad)
    )
    return rain.transpose("lat", "lon")


def sample(rain, cells: dict[str, tuple[float, float]], day: date, source: str) -> list[dict]:
    """Rows for rain_daily: the pixel nearest each query cell's centre (pure; tested)."""
    lats, lons = rain["lat"].values, rain["lon"].values
    values = rain.values.astype("float64")
    rows = []
    for cell, (lat, lon) in cells.items():
        v = values[int(np.abs(lats - lat).argmin()), int(np.abs(lons - lon).argmin())]
        ok = np.isfinite(v) and 0 <= v <= MAX_MM
        rows.append({"source": source, "query_cell": cell, "day": day,
                     "rain_mm": float(v) if ok else None})  # fmt: skip
    return rows


def window_path(pack_name: str, source: str, day: date) -> Path:
    return store.raw_dir(NAME, day) / f"{source}_{pack_name}_{day:%Y%m%d}.nc"


def _granule_day(granule) -> date:
    start = granule["umm"]["TemporalExtent"]["RangeDateTime"]["BeginningDateTime"]
    return date.fromisoformat(start[:10])


def ingest(pack, engine, start: date, end: date, api=None) -> dict:
    if not credentials() and api is None:
        return {"blocked": BLOCKED}
    import xarray as xr

    if api is None:
        import earthaccess as api

        api.login(strategy="environment")
    cells = build.query_cells(pack.name)
    held: dict[date, tuple[str, Path]] = {}
    for source, product in PRODUCTS.items():  # Final first; Late only fills what Final lacks
        granules = api.search_data(short_name=product, version=VERSION,
                                   temporal=(start.isoformat(), end.isoformat()))  # fmt: skip
        for g in granules:
            day = _granule_day(g)
            if day in held or not start <= day <= end:
                continue
            out = window_path(pack.name, source, day)
            if not out.exists():
                with tempfile.TemporaryDirectory() as tmp:
                    (path,) = api.download([g], local_path=tmp)
                    with xr.open_dataset(path) as ds:
                        body = cut(ds, pack.bbox).load().to_dataset().to_netcdf()
                store.write_raw(
                    NAME, day, out.name, bytes(body), g["umm"].get("GranuleUR", product)
                )
            held[day] = (source, out)
    rows = []
    for day, (source, path) in sorted(held.items()):
        with xr.open_dataset(path) as ds:
            rows += sample(ds["precipitation"], cells, day, source)
    n = series.upsert(engine, "rain_daily", rows) if rows else 0
    if held:
        catalog.record(
            NAME, title=TITLE, url=URL, licence=LICENCE, citation=CITATION,
            date_range=f"{min(held)} to {max(held)} (UTC days, requested windows only)",
            variables=["rain (mm per UTC day)"], files=[p for _, p in held.values()],
            region=pack.name,
        )  # fmt: skip
    late = sum(1 for s, _ in held.values() if s == "imerg_late")
    return {"query_cells": len(cells), "days": len(held), "late_run_days": late, "rows": n,
            "fetched_at": datetime.now(UTC).isoformat(timespec="seconds")}  # fmt: skip

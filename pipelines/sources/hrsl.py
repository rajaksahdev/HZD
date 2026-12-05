"""HRSL population (Meta and CIESIN, general population, about 30 m) per cell (Stage 27a).

python -m pipelines.ingest --region mumbai --source hrsl

The pack's population source is `population:` in region.yaml. Mumbai uses HRSL: WorldPop's
constrained 2025 grid puts people only on mapped buildings and counts 4.07 M in the 24 wards,
against 13.2 M here and 12.4 M in the 2011 Census (decided 2026-12-05). HRSL spreads 2015-era
census counts over buildings seen from space.

Read as a window over the pack bbox from the cloud-optimised GeoTIFFs on AWS open data (the
same VRT as Stage 12), saved once as raw/hrsl/hrsl_general_<pack>.tif. People per cell are
summed exactly like WorldPop (`worldpop.population`): pixels whose centre is in the cell and in
the pack's area; nodata and negative pixels dropped.
"""

from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import rasterio
from rasterio.windows import from_bounds

from api.config import settings
from pipelines import catalog, store
from pipelines.sources import worldpop
from regions import build

NAME = "hrsl"
URL = "https://dataforgood-fb-data.s3.amazonaws.com/hrsl-cogs/hrsl_general/hrsl_general-latest.vrt"
TITLE = "High Resolution Settlement Layer (HRSL), general population, about 30 m"
LICENCE = "CC BY 4.0 (Meta and CIESIN, Columbia University)"
CITATION = (
    "Facebook Connectivity Lab and CIESIN, Columbia University (2016), High Resolution "
    "Settlement Layer; Data for Good at Meta"
)
SOURCE_LABEL = "HRSL general (Meta/CIESIN) 30 m"


def window_path(pack_name: str) -> Path:
    return settings.raw_dir / NAME / f"hrsl_general_{pack_name}.tif"


def fetch(pack) -> Path:
    out = window_path(pack.name)
    if out.exists():
        return out
    env = rasterio.Env(
        GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
        GDAL_HTTP_MAX_RETRY="4",
        GDAL_HTTP_RETRY_DELAY="10",
        GDAL_HTTP_USERAGENT=store.USER_AGENT,
    )
    with env, rasterio.open(f"/vsicurl/{URL}") as src:
        window = from_bounds(*pack.bbox, src.transform).round_offsets().round_lengths()
        data = src.read(1, window=window).astype("float32")
        if src.nodata is not None and not np.isnan(src.nodata):
            data[data == src.nodata] = np.nan
        profile = {
            "driver": "GTiff", "dtype": "float32", "count": 1, "crs": src.crs, "nodata": np.nan,
            "width": data.shape[1], "height": data.shape[0],
            "transform": src.window_transform(window), "compress": "deflate",
        }  # fmt: skip
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".part")
    with rasterio.open(tmp, "w", **profile) as dst:
        dst.write(data, 1)
    tmp.replace(out)
    store.log_download(NAME, datetime.now(UTC).date(), out, URL)
    return out


def ingest(pack, engine=None) -> dict:
    path = fetch(pack)
    catalog.record(
        NAME, title=TITLE, url=URL, licence=LICENCE, citation=CITATION,
        date_range="about 2015 (census counts spread over 2015-2018 imagery)",
        variables=["people per 1 arc-second pixel (about 30 m)"], files=[path], region=pack.name,
    )  # fmt: skip
    area = build.pack_area(pack.name, pack.area_layer)
    cells = build.pack_cells(pack.name)
    with rasterio.open(path) as src:
        values, transform, nodata = src.read(1), src.transform, src.nodata
    rows = []
    for res in (7, 8):
        polys = {c: build.cell_polygon(c) for c in cells[res]}
        found = worldpop.population(values, transform, nodata, polys, area)
        rows += [{"c": c, "population": found.get(c, 0.0), "population_source": SOURCE_LABEL}
                 for c in cells[res]]  # fmt: skip
    build.update_cells(rows, ["population", "population_source"])
    res8 = set(cells[8])
    total = sum(r["population"] for r in rows if r["c"] in res8)
    return {"file": path.name, "mb": round(path.stat().st_size / 1e6, 1), "people": round(total)}

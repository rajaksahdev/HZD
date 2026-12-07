"""WorldPop population, India, 100 m, 2025, constrained (Stage 27b).

python -m pipelines.ingest --region mumbai --source worldpop

Release R2025A, year 2025 (the release year; 2026-2030 in the same release are projections).
"Constrained" puts people only where buildings are mapped. Only each pack's bbox is read from
the 778 MB national file (HTTP byte ranges); if that fails, the whole file is downloaded once.
Population per cell = sum of the 100 m pixels whose centre lies in the cell and inside the
pack's area (Mumbai: the wards, so people in Thane or on the sea side of a shore cell are not
counted). Nodata and negative pixels are dropped.
"""

from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import rasterio
from rasterio.features import rasterize
from rasterio.windows import from_bounds

from api.config import settings
from pipelines import catalog, store
from regions import build

NAME = "worldpop"


def file_name(country: str = "IND") -> str:
    return f"{country.lower()}_pop_2025_CN_100m_R2025A_v1.tif"


def url(country: str = "IND") -> str:
    """The national file; Nepal's (NPL) from Stage 30b, same release and method."""
    return (
        "https://data.worldpop.org/GIS/Population/Global_2015_2030/R2025A/2025/"
        f"{country}/v1/100m/constrained/{file_name(country)}"
    )


FILE = file_name()
URL = url()
SOURCE_LABEL = "WorldPop R2025A 2025 constrained 100 m"
LICENCE = "CC BY 4.0 (WorldPop, University of Southampton)"


def window_path(pack_name: str, country: str = "IND") -> Path:
    return settings.raw_dir / NAME / f"{Path(file_name(country)).stem}_{pack_name}.tif"


def _env():
    return rasterio.Env(
        GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
        GDAL_HTTP_MAX_RETRY="4",
        GDAL_HTTP_RETRY_DELAY="10",
        GDAL_HTTP_TIMEOUT="120",
        GDAL_HTTP_USERAGENT=store.USER_AGENT,
    )


def _save_window(src, bbox, out: Path, url: str) -> Path:
    window = from_bounds(*bbox, src.transform).round_offsets().round_lengths()
    data = src.read(1, window=window)
    profile = {
        "driver": "GTiff", "dtype": data.dtype, "count": 1, "crs": src.crs,
        "nodata": src.nodata, "width": data.shape[1], "height": data.shape[0],
        "transform": src.window_transform(window), "compress": "deflate",
    }  # fmt: skip
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".part")
    with rasterio.open(tmp, "w", **profile) as dst:
        dst.write(data, 1)
    tmp.replace(out)
    store.log_download(NAME, datetime.now(UTC).date(), out, url)
    return out


def national_file(country: str = "IND") -> Path | None:
    """The whole national file, if a ranged read failed once and it was downloaded."""
    files = sorted(settings.raw_dir.glob(f"{NAME}/*/*/*/{file_name(country)}"))
    return files[-1] if files else None


def fetch(pack) -> Path:
    country, link = pack.country, url(pack.country)
    out = window_path(pack.name, country)
    if out.exists():
        return out
    whole = national_file(country)
    if whole:  # already on disk: cut the window locally
        with rasterio.open(whole) as src:
            return _save_window(src, pack.bbox, out, link)
    try:
        with _env(), rasterio.open(f"/vsicurl/{link}") as src:
            return _save_window(src, pack.bbox, out, link)
    except rasterio.errors.RasterioIOError:
        whole = national_file(country) or store.stream_raw(
            NAME, datetime.now(UTC).date(), file_name(country), link
        )
        with rasterio.open(whole) as src:
            return _save_window(src, pack.bbox, out, link)


def population(values: np.ndarray, transform, nodata, cells: dict, area) -> dict[str, float]:
    """People per cell from a population grid (pure; used by the tests)."""
    v = values.astype("float64")
    ok = np.isfinite(v) & (v >= 0)
    if nodata is not None:
        ok &= v != nodata
    inside = rasterize([(area, 1)], out_shape=v.shape, transform=transform, dtype="uint8") == 1
    flat = v.ravel()
    return {
        cell: float(flat[idx].sum())
        for cell, idx in build.cell_pixels(v.shape, transform, cells, ok & inside).items()
    }


def ingest(pack, engine=None) -> dict:
    path = fetch(pack)
    catalog.record(
        NAME,
        title="WorldPop India population, 100 m, constrained"
        if pack.country == "IND"
        else f"WorldPop {pack.country} population, 100 m, constrained",
        url=url(pack.country),
        licence=LICENCE,
        date_range="2025 (modelled estimate, release R2025A)",
        variables=["people per 100 m pixel"],
        files=[path],
        region=pack.name,
        citation="WorldPop (www.worldpop.org), Global2 R2025A, University of Southampton",
    )
    area = build.pack_area(pack.name, pack.area_layer)
    cells = build.pack_cells(pack.name)
    with rasterio.open(path) as src:
        values, transform, nodata = src.read(1), src.transform, src.nodata
    rows = []
    for res in (7, 8):
        polys = {c: build.cell_polygon(c) for c in cells[res]}
        found = population(values, transform, nodata, polys, area)
        rows += [{"c": c, "p": found.get(c, 0.0), "s": SOURCE_LABEL} for c in cells[res]]
    build.update_cells(
        [{"c": r["c"], "population": r["p"], "population_source": r["s"]} for r in rows],
        ["population", "population_source"],
    )
    total = sum(r["p"] for r in rows if r["c"] in set(cells[8]))
    return {"file": path.name, "mb": round(path.stat().st_size / 1e6, 1), "people": round(total)}

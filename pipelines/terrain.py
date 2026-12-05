"""Terrain derived from the Copernicus GLO-30 DEM (Stage 27b): slope, flow, streams, HAND.

python -m pipelines.ingest --region mumbai --source terrain

Steps (pysheds, D8 routing): fill pits and depressions, resolve flats, flow direction, flow
accumulation; a stream starts where at least `hand.stream_km2` (region.yaml) drains to a pixel;
HAND (height above nearest drainage) is each pixel's height above the stream pixel it drains
to. On the coast, sea pixels (at or below 0.5 m and connected to the edge of the window) count
as drainage, so HAND there is height above the sea. Slope is computed on the unfilled DEM.

Outputs in data/processed/terrain/<pack>/: dem_filled.tif, slope.tif, flowdir.tif, flowacc.tif,
streams.tif, hand.tif and rivers.geojson (streams draining at least RIVER_KM2, as lines).
"""

import gc
import json
from pathlib import Path

import numpy as np
import rasterio
from pysheds.grid import Grid
from pysheds.sview import Raster, ViewFinder
from scipy import ndimage

from api.config import settings
from regions.build import M_PER_DEG, slope_degrees

if not hasattr(np, "in1d"):  # pysheds 0.5 (the latest) still calls np.in1d, gone in NumPy 2.4

    def _in1d(ar1, ar2, assume_unique=False, invert=False, **kwargs):
        return np.isin(ar1, ar2, assume_unique=assume_unique, invert=invert, **kwargs).ravel()

    np.in1d = _in1d

SEA_MAX_M = 0.5
RIVER_KM2 = 25.0  # drainage area of the lines written to rivers.geojson (main rivers only)
OUTPUTS = ("dem_filled", "slope", "flowdir", "flowacc", "streams", "hand")


def out_dir(pack: str) -> Path:
    return settings.processed_dir / "terrain" / pack


def pixel_km2(transform, rows: int) -> float:
    """Area of one pixel at the window's middle latitude, in km2."""
    lat = transform.f + transform.e * rows / 2
    return (
        (abs(transform.e) * M_PER_DEG) * (transform.a * M_PER_DEG * np.cos(np.radians(lat))) / 1e6
    )


def sea_mask(dem: np.ndarray) -> np.ndarray:
    """Low pixels connected to the edge of the window (the sea), not inland low ground."""
    low = np.nan_to_num(dem, nan=0.0) <= SEA_MAX_M
    labels, _ = ndimage.label(low)
    edge = np.unique(np.concatenate([labels[0], labels[-1], labels[:, 0], labels[:, -1]]))
    return np.isin(labels, edge[edge > 0])


def derive(dem: np.ndarray, transform, crs, stream_km2: float) -> dict:
    """All terrain layers for one DEM window (lon/lat grid). NaN = no data."""
    dem = dem.astype("float64")
    nodata = -9999.0
    filled_in = np.where(np.isfinite(dem), dem, nodata)
    vf = ViewFinder(affine=transform, shape=dem.shape, crs=crs, nodata=nodata)
    mask_vf = ViewFinder(affine=transform, shape=dem.shape, crs=crs, nodata=False)
    grid = Grid(viewfinder=vf)
    raster = Raster(filled_in, viewfinder=vf)
    pits = grid.fill_pits(raster)
    del raster
    flooded = grid.fill_depressions(pits)
    del pits
    inflated = grid.resolve_flats(flooded)
    del flooded
    gc.collect()
    fdir = grid.flowdir(inflated)
    acc = grid.accumulation(fdir)
    threshold = stream_km2 / pixel_km2(transform, dem.shape[0])
    sea = sea_mask(dem)
    streams = (np.asarray(acc) >= threshold) | sea
    hand = grid.compute_hand(fdir, inflated, Raster(streams, viewfinder=mask_vf), nodata_out=np.nan)
    hand = np.asarray(hand, dtype="float32")
    hand[~np.isfinite(dem)] = np.nan
    rivers_mask = (np.asarray(acc) >= RIVER_KM2 / pixel_km2(transform, dem.shape[0])) & ~sea
    rivers = (
        grid.extract_river_network(fdir, Raster(rivers_mask, viewfinder=mask_vf))
        if rivers_mask.any()
        else {"type": "FeatureCollection", "features": []}
    )
    out = {
        "dem_filled": np.asarray(inflated, dtype="float32"),
        "slope": slope_degrees(dem, transform).astype("float32"),
        "flowdir": np.asarray(fdir).astype("int16"),
        "flowacc": np.asarray(acc, dtype="float32"),
        "streams": streams.astype("uint8"),
        "hand": hand,
        "rivers": json.loads(json.dumps(rivers, default=float)),
        "threshold_pixels": float(threshold),
    }
    out["dem_filled"][~np.isfinite(dem)] = np.nan
    return out


def save(pack: str, layers: dict, transform, crs) -> list[Path]:
    folder = out_dir(pack)
    folder.mkdir(parents=True, exist_ok=True)
    paths = []
    for name in OUTPUTS:
        data = layers[name]
        nodata = np.nan if data.dtype.kind == "f" else None
        path = folder / f"{name}.tif"
        with rasterio.open(
            path, "w", driver="GTiff", width=data.shape[1], height=data.shape[0], count=1,
            dtype=data.dtype, crs=crs, transform=transform, nodata=nodata, compress="deflate",
            tiled=True,
        ) as dst:  # fmt: skip
            dst.write(data, 1)
        paths.append(path)
    rivers = folder / "rivers.geojson"
    rivers.write_text(json.dumps(layers["rivers"]), encoding="utf-8")
    return [*paths, rivers]


def run(pack, dem_path: Path) -> dict:
    with rasterio.open(dem_path) as src:
        dem = src.read(1).astype("float32")
        if src.nodata is not None:
            dem[dem == src.nodata] = np.nan
        transform, crs = src.transform, src.crs
    layers = derive(dem, transform, crs, pack.hand.stream_km2)
    save(pack.name, layers, transform, crs)
    hand = layers["hand"]
    return {
        "pixels": int(dem.size),
        "stream_pixels": int(layers["streams"].sum()),
        "hand_missing_share": round(float(np.isnan(hand[np.isfinite(dem)]).mean()), 4),
        "river_lines": len(layers["rivers"]["features"]),
    }


def read(pack: str, name: str) -> tuple[np.ndarray, object]:
    with rasterio.open(out_dir(pack) / f"{name}.tif") as src:
        return src.read(1), src.transform


def cell_rows(pack_name: str, area_layer: str) -> list[dict]:
    """HAND mean / min / p10 and mean slope per cell, over its pixels inside the pack's area."""
    from rasterio.features import rasterize

    from regions import build

    hand, transform = read(pack_name, "hand")
    slope, _ = read(pack_name, "slope")
    area = build.pack_area(pack_name, area_layer)
    inside = rasterize([(area, 1)], out_shape=hand.shape, transform=transform, dtype="uint8") == 1
    h, s = hand.ravel().astype("float64"), slope.ravel().astype("float64")
    rows = []
    for cells in build.pack_cells(pack_name).values():
        polys = {c: build.cell_polygon(c) for c in cells}
        for cell, idx in build.cell_pixels(hand.shape, transform, polys, inside).items():
            hh, ss = h[idx][np.isfinite(h[idx])], s[idx][np.isfinite(s[idx])]
            rows.append(
                {
                    "c": cell,
                    "hand_mean_m": float(hh.mean()) if hh.size else None,
                    "hand_min_m": float(hh.min()) if hh.size else None,
                    "hand_p10_m": float(np.percentile(hh, 10)) if hh.size else None,
                    "slope_mean_deg": float(ss.mean()) if ss.size else None,
                }
            )
    return rows


def ingest(pack, engine=None) -> dict:
    from pipelines.sources import copdem
    from regions import build

    info = run(pack, copdem.fetch(pack))
    rows = cell_rows(pack.name, pack.area_layer)
    build.update_cells(rows, ["hand_mean_m", "hand_min_m", "hand_p10_m", "slope_mean_deg"])
    info["cells_with_hand"] = sum(r["hand_mean_m"] is not None for r in rows)
    return info

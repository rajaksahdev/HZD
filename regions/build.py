"""Build a region pack's H3 cells in PostGIS (Stage 26).

python -m regions.build --fetch                     district boundaries (DataMeet, once)
python -m regions.build --region mumbai             cells, admin units, shares, elevation
python -m regions.build --region NAME --no-dem      the same without elevation statistics
python -m regions.build --list                      what each pack holds

Cells: every res-8 cell whose hexagon touches the pack's area (the union of its `area_layer`
polygons: Mumbai's wards, or Chamoli and Rudraprayag), plus their res-7 parents.
Shares: for each cell and admin unit, the share of the cell's area inside the unit, computed in
PostGIS on the sphere; the unit with the largest share is the cell's primary unit.
Elevation: Copernicus GLO-30 (a surface model: buildings and trees included), over the part of
each cell inside the pack's area: min, mean, max, 10th and 90th percentile, mean slope.
"""

import argparse
import math
import sys
import time
from pathlib import Path

import geopandas as gpd
import h3
import numpy as np
import pandas as pd
import rasterio
from rasterio.features import rasterize
from rasterio.merge import merge
from shapely.geometry import Polygon, mapping
from shapely.ops import unary_union
from sqlalchemy import text

import regions
from api.config import settings
from api.db import engine, init_db
from pipelines import static, store
from regions import boundaries

M_PER_DEG = 111_320.0
DEM_SOURCE = "copdem30"
TILE_URL = static.DEM_URL  # Copernicus_DSM_COG_10_{t}_DEM, t like N30_00_E079_00


# --- H3 (pure) ------------------------------------------------------------------------------


def cover(geom, res: int) -> set[str]:
    """Cells of resolution `res` whose hexagon overlaps the (multi)polygon `geom` (lon/lat)."""
    shape = h3.geo_to_h3shape(mapping(geom))
    return set(h3.h3shape_to_cells_experimental(shape, res, contain="overlap"))


def cell_polygon(cell: str) -> Polygon:
    return Polygon([(lng, lat) for lat, lng in h3.cell_to_boundary(cell)])


def cells_for(area) -> dict[int, set[str]]:
    res8 = cover(area, 8)
    return {7: {h3.cell_to_parent(c, 7) for c in res8}, 8: res8}


# --- Terrain (pure) -------------------------------------------------------------------------


def slope_degrees(dem: np.ndarray, transform) -> np.ndarray:
    """Slope of a lon/lat grid in degrees, with pixel sizes in metres at each row's latitude."""
    z = dem.astype("float64")
    rows = np.arange(z.shape[0])
    lat = transform.f + (rows + 0.5) * transform.e
    dy = abs(transform.e) * M_PER_DEG
    dx = transform.a * M_PER_DEG * np.cos(np.radians(lat))
    dz_dy = np.gradient(z, axis=0) / dy
    dz_dx = np.gradient(z, axis=1) / dx[:, None]
    return np.degrees(np.arctan(np.hypot(dz_dx, dz_dy)))


def cell_pixels(shape, transform, cells: dict[str, Polygon], keep=None) -> dict[str, np.ndarray]:
    """Flat indices of the pixels whose centre is in each cell (and where `keep` is true).
    Cells with no such pixel are left out. Shared by elevation, HAND and population (27b)."""
    ids = list(cells)
    labels = rasterize(
        ((cells[c], i + 1) for i, c in enumerate(ids)),
        out_shape=shape,
        transform=transform,
        fill=0,
        dtype="int32",
    ).ravel()
    sel = labels > 0
    if keep is not None:
        sel &= np.asarray(keep).ravel()
    index = np.flatnonzero(sel)
    lab = labels[index]
    order = np.argsort(lab, kind="stable")
    index, lab = index[order], lab[order]
    cuts = np.flatnonzero(np.diff(lab)) + 1
    return {ids[g[0] - 1]: i for g, i in zip(np.split(lab, cuts), np.split(index, cuts),
                                              strict=True) if len(g)}  # fmt: skip


def zonal_stats(dem: np.ndarray, transform, cells: dict[str, Polygon], mask=None) -> dict:
    """Elevation and slope statistics per cell, over pixels whose centre is in the cell (and in
    `mask`, when given). Cells with no such pixel are left out."""
    keep = np.isfinite(dem) if mask is None else np.isfinite(dem) & mask
    slope = slope_degrees(dem, transform).ravel()
    z_all = dem.ravel().astype("float64")
    out = {}
    for cell, idx in cell_pixels(dem.shape, transform, cells, keep).items():
        zz = z_all[idx]
        p10, p90 = np.percentile(zz, [10, 90])
        out[cell] = {
            "elev_min_m": float(zz.min()),
            "elev_mean_m": float(zz.mean()),
            "elev_max_m": float(zz.max()),
            "elev_p10_m": float(p10),
            "elev_p90_m": float(p90),
            "slope_mean_deg": float(slope[idx].mean()),
        }
    return out


def dem_tiles(bounds) -> list[str]:
    min_lon, min_lat, max_lon, max_lat = bounds
    return [
        f"N{lat:02d}_00_E{lon:03d}_00"
        for lat in range(math.floor(min_lat), math.ceil(max_lat))
        for lon in range(math.floor(min_lon), math.ceil(max_lon))
    ]


# --- Downloads ------------------------------------------------------------------------------


def dem_path(name: str) -> Path:
    return settings.raw_dir / "dem" / f"copdem30_{name}.tif"


def fetch_dem(name: str, bounds) -> Path:
    """The pack's window of Copernicus GLO-30, read from the public tiles (sea tiles don't
    exist and are skipped). Kept once; the manifest records its checksum."""
    path = dem_path(name)
    if path.exists():
        return path
    env = rasterio.Env(
        GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
        GDAL_HTTP_MAX_RETRY="4",
        GDAL_HTTP_RETRY_DELAY="10",
        GDAL_HTTP_USERAGENT=store.USER_AGENT,
    )
    with env:
        sources = []
        for tile in dem_tiles(bounds):
            try:
                sources.append(rasterio.open(f"/vsicurl/{TILE_URL.format(t=tile)}"))
            except rasterio.errors.RasterioIOError:
                continue  # no tile: all sea
        if not sources:
            raise RuntimeError(f"no Copernicus DEM tile covers {bounds}")
        data, transform = merge(sources, bounds=bounds)
        crs, nodata = sources[0].crs, sources[0].nodata
        for src in sources:
            src.close()
    profile = {
        "driver": "GTiff",
        "dtype": data.dtype,
        "count": 1,
        "crs": crs,
        "nodata": nodata,
        "width": data.shape[2],
        "height": data.shape[1],
        "transform": transform,
        "compress": "deflate",
    }
    static._save(path, data[0], profile, TILE_URL.format(t="{" + ",".join(dem_tiles(bounds)) + "}"))
    return path


# --- Admin polygons -------------------------------------------------------------------------


def admin_units(pack: regions.RegionPack, layer: str) -> gpd.GeoDataFrame:
    """unit_id, name, lgd_code, lgd_verified, census_state, geometry for one admin layer."""
    spec = pack.layer(layer)
    if spec.source == "wards_table":
        with engine.connect() as conn:
            table = gpd.read_postgis(
                "SELECT ward_id AS unit_id, name, geometry FROM wards ORDER BY ward_id",
                conn,
                geom_col="geometry",
            )
        for col, value in (("lgd_code", None), ("lgd_verified", False), ("census_state", None)):
            table[col] = value
        return table
    if spec.source == "geoboundaries":
        return boundaries.geoboundary_units(pack.country, spec.units)
    districts = boundaries.districts()
    rows = []
    for unit in spec.units:
        match = districts[districts["censuscode"] == unit.census]
        if len(match) != 1:
            raise ValueError(f"Census district {unit.census} ({unit.name}) not found once")
        row = match.iloc[0]
        rows.append(
            {
                "unit_id": str(unit.census),
                "name": unit.name,
                "lgd_code": unit.lgd,
                "lgd_verified": unit.lgd_verified,
                "census_state": int(row["ST_CEN_CD"]),
                "geometry": row.geometry,
            }
        )
    return gpd.GeoDataFrame(rows, geometry="geometry", crs=4326)


# --- Database -------------------------------------------------------------------------------

SHARES = text(
    """
    INSERT INTO cell_admin (region_id, cell_id, layer, unit_id, share, is_primary)
    SELECT :r, cell_id, :layer, unit_id, share,
           row_number() OVER (PARTITION BY cell_id ORDER BY share DESC, unit_id) = 1
    FROM (
        SELECT c.cell_id, u.unit_id,
               LEAST(1.0, CASE WHEN ST_Within(c.geometry, u.geometry) THEN 1.0
                    ELSE ST_Area(ST_Intersection(c.geometry, u.geometry)::geography)
                         / ST_Area(c.geometry::geography) END) AS share
        FROM region_cells rc
        JOIN cells c ON c.cell_id = rc.cell_id
        JOIN admin_units u ON u.region_id = :r AND u.layer = :layer
             AND ST_Intersects(c.geometry, u.geometry)
        WHERE rc.region_id = :r
    ) s
    WHERE share > 0
    """
)


def _write(pack: regions.RegionPack, region_id: str, layers: dict, cells: dict) -> None:
    b = pack.bbox
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO regions (region_id, title, bbox, config_sha256, loaded_at) "
                "VALUES (:r, :t, ST_MakeEnvelope(:x0, :y0, :x1, :y1, 4326), :sha, now()) "
                "ON CONFLICT (region_id) DO UPDATE SET title = EXCLUDED.title, "
                "bbox = EXCLUDED.bbox, config_sha256 = EXCLUDED.config_sha256, "
                "loaded_at = EXCLUDED.loaded_at"
            ),
            {"r": region_id, "t": pack.title, "x0": b[0], "y0": b[1], "x1": b[2], "y1": b[3],
             "sha": regions.sha256(pack.name)},
        )  # fmt: skip
        conn.execute(text("DELETE FROM admin_units WHERE region_id = :r"), {"r": region_id})
        conn.execute(text("DELETE FROM region_cells WHERE region_id = :r"), {"r": region_id})
        for layer, table in layers.items():
            conn.execute(
                text(
                    "INSERT INTO admin_units (region_id, layer, unit_id, name, lgd_code, "
                    "geometry) VALUES (:r, :layer, :u, :n, :lgd, ST_Multi(ST_CollectionExtract("
                    "ST_MakeValid(ST_GeomFromWKB(:g, 4326)), 3)))"
                ),
                [
                    {"r": region_id, "layer": layer, "u": row.unit_id, "n": row.name,
                     "lgd": row.lgd_code, "g": row.geometry.wkb}
                    for row in table.itertuples()
                ],
            )  # fmt: skip
        for res in (7, 8):
            conn.execute(
                text(
                    "INSERT INTO cells (cell_id, res, parent_id, geometry, centroid, area_km2) "
                    "VALUES (:c, :res, :p, ST_GeomFromText(:g, 4326), "
                    "ST_SetSRID(ST_MakePoint(:lon, :lat), 4326), :a) "
                    "ON CONFLICT (cell_id) DO UPDATE SET geometry = EXCLUDED.geometry, "
                    "centroid = EXCLUDED.centroid, area_km2 = EXCLUDED.area_km2"
                ),
                [
                    {"c": c, "res": res, "p": h3.cell_to_parent(c, 7) if res == 8 else None,
                     "g": cell_polygon(c).wkt, "lon": h3.cell_to_latlng(c)[1],
                     "lat": h3.cell_to_latlng(c)[0], "a": h3.cell_area(c, unit="km^2")}
                    for c in sorted(cells[res])
                ],
            )  # fmt: skip
        conn.execute(
            text("INSERT INTO region_cells (region_id, cell_id) VALUES (:r, :c)"),
            [{"r": region_id, "c": c} for res in (7, 8) for c in sorted(cells[res])],
        )
        for layer in layers:
            conn.execute(SHARES, {"r": region_id, "layer": layer})
        conn.execute(
            text(
                "UPDATE cells SET land_share = s.total FROM (SELECT cell_id, "
                "LEAST(1.0, SUM(share)) AS total FROM cell_admin WHERE region_id = :r "
                "AND layer = :layer GROUP BY cell_id) s WHERE cells.cell_id = s.cell_id"
            ),
            {"r": region_id, "layer": pack.area_layer},
        )
        if "district" in layers and layers["district"]["census_state"].notna().all():
            info = layers["district"].set_index("unit_id")
            lgd = {u: None if pd.isna(v) else int(v) for u, v in info["lgd_code"].items()}
            primary = conn.execute(
                text(
                    "SELECT cell_id, unit_id FROM cell_admin WHERE region_id = :r "
                    "AND layer = 'district' AND is_primary"
                ),
                {"r": region_id},
            ).fetchall()
            conn.execute(
                text(
                    "UPDATE cells SET census_district = :cd, census_state = :cs, "
                    "district_lgd = :lgd, lgd_verified = :v, state_lgd = NULL "
                    "WHERE cell_id = :c"
                ),
                [
                    {"c": c, "cd": int(u), "cs": int(info.at[u, "census_state"]),
                     "lgd": lgd[u], "v": bool(info.at[u, "lgd_verified"])}
                    for c, u in primary
                ],
            )  # fmt: skip


def _elevation(pack: regions.RegionPack, area, cells: dict) -> int:
    path = fetch_dem(pack.name, _padded(area.bounds, 0.01))
    with rasterio.open(path) as src:
        dem = src.read(1).astype("float32")
        if src.nodata is not None:
            dem[dem == src.nodata] = np.nan
        transform = src.transform
    inside = rasterize([(area, 1)], out_shape=dem.shape, transform=transform, dtype="uint8") == 1
    rows = []
    for res in (7, 8):
        stats = zonal_stats(dem, transform, {c: cell_polygon(c) for c in cells[res]}, inside)
        rows += [{"c": c, "src": DEM_SOURCE, **v} for c, v in stats.items()]
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE cells SET elev_min_m = :elev_min_m, elev_mean_m = :elev_mean_m, "
                "elev_max_m = :elev_max_m, elev_p10_m = :elev_p10_m, elev_p90_m = :elev_p90_m, "
                "slope_mean_deg = :slope_mean_deg, dem_source = :src WHERE cell_id = :c"
            ),
            rows,
        )
    return len(rows)


def _padded(bounds, pad: float):
    return (bounds[0] - pad, bounds[1] - pad, bounds[2] + pad, bounds[3] + pad)


def build(name: str, region_id: str | None = None, dem: bool = True, layers=None) -> dict:
    """Build one pack. `region_id` and `layers` exist for tests (a separate pack id, ward layer
    only). Returns counts."""
    pack = regions.load(name)
    region_id = region_id or pack.name
    wanted = layers or [a.layer for a in pack.admin_layers]
    tables = {layer: admin_units(pack, layer) for layer in wanted}
    area = unary_union(list(tables[pack.area_layer].geometry))
    b = pack.bbox
    if not (b[0] <= area.bounds[0] and b[1] <= area.bounds[1]
            and area.bounds[2] <= b[2] and area.bounds[3] <= b[3]):  # fmt: skip
        raise ValueError(f"{name}: the area {area.bounds} is not inside the bbox {b}")
    cells = cells_for(area)
    _write(pack, region_id, tables, cells)
    with_stats = _elevation(pack, area, cells) if dem else 0
    return {"res7": len(cells[7]), "res8": len(cells[8]), "with_elevation": with_stats}


def pack_area(region_id: str, layer: str):
    """The union of a built pack's area polygons, from PostGIS (shapely, lon/lat)."""
    from shapely import wkb as shapely_wkb

    with engine.connect() as conn:
        g = conn.execute(
            text(
                "SELECT ST_AsBinary(ST_Union(geometry)) FROM admin_units "
                "WHERE region_id = :r AND layer = :l"
            ),
            {"r": region_id, "l": layer},
        ).scalar()
    if g is None:
        raise RuntimeError(f"pack {region_id} not built: run python -m regions.build --region")
    return shapely_wkb.loads(bytes(g))


def pack_cells(region_id: str) -> dict[int, list[str]]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT c.cell_id, c.res FROM region_cells rc JOIN cells c USING (cell_id) "
                "WHERE rc.region_id = :r ORDER BY c.cell_id"
            ),
            {"r": region_id},
        ).fetchall()
    out: dict[int, list[str]] = {7: [], 8: []}
    for cell, res in rows:
        out[res].append(cell)
    return out


def update_cells(rows: list[dict], columns: list[str]) -> int:
    """UPDATE cells SET <columns> from rows with a `c` key (cell id)."""
    if not rows:
        return 0
    sets = ", ".join(f"{col} = :{col}" for col in columns)
    with engine.begin() as conn:
        conn.execute(text(f"UPDATE cells SET {sets} WHERE cell_id = :c"), rows)
    return len(rows)


def query_cells(region_id: str, res: int = 5) -> dict[str, tuple[float, float]]:
    """The pack's query cells (res-5 parents of its res-8 cells) -> (lat, lon) of each centre.
    Dated sources are fetched once per query cell (Stage 27a)."""
    parents = {h3.cell_to_parent(c, res) for c in pack_cells(region_id)[8]}
    return {q: h3.cell_to_latlng(q) for q in sorted(parents)}


def set_query_cells(region_id: str, res: int = 5) -> int:
    """Fill cells.query_cell (the res-5 parent) for the pack's res-7/8 cells."""
    rows = [
        {"c": c, "query_cell": h3.cell_to_parent(c, res)}
        for cells in pack_cells(region_id).values()
        for c in cells
    ]
    return update_cells(rows, ["query_cell"])


def summary() -> list[tuple]:
    with engine.connect() as conn:
        return conn.execute(
            text(
                "SELECT rc.region_id, c.res, count(*), count(c.elev_mean_m), "
                "count(c.census_district), round(sum(c.area_km2 * coalesce(c.land_share, 0))) "
                "FROM region_cells rc JOIN cells c USING (cell_id) "
                "GROUP BY rc.region_id, c.res ORDER BY 1, 2"
            )
        ).fetchall()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--region", choices=regions.names())
    parser.add_argument("--fetch", action="store_true", help="download district boundaries")
    parser.add_argument("--no-dem", action="store_true", help="skip elevation statistics")
    parser.add_argument("--list", action="store_true")
    args = parser.parse_args(argv)
    if not (args.region or args.fetch or args.list):
        parser.error("give --region NAME, --fetch or --list")
    init_db()
    if args.fetch or args.region:
        for path in boundaries.fetch():
            print(f"saved {path.relative_to(settings.raw_dir).as_posix()}")
    if args.region:
        started = time.monotonic()
        counts = build(args.region, dem=not args.no_dem)
        print(f"{args.region}: {counts} in {time.monotonic() - started:.0f} s")
    if args.list or args.region:
        print("region                 res  cells  elevation  district  land km2")
        for region_id, res, n, elev, district, land in summary():
            print(f"{region_id:22} {res:3} {n:6} {elev:10} {district:9} {land:9}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""District boundaries for the region packs (Stage 26).

Source: DataMeet, India district map (Census 2011 districts), shapefile, CC BY 2.5 IN
(https://github.com/datameet/maps/tree/master/Districts/Census_2011). The four shapefile parts
are saved unchanged to the raw zone, each logged with its SHA-256 in data/raw/manifest.jsonl.

LGD codes are not in this file. The Local Government Directory only serves its lists behind a
captcha, so no LGD code is downloaded or guessed here: a pack may name a code in region.yaml,
marked verified or not.

Outside India (Stage 30b): geoBoundaries gbOpen ADM2, one GeoJSON per country, Public Domain
(Runfola et al. 2020, PLoS ONE 15(4): e0231866). Nepal's file holds the 75 districts of 2006
(Nepal has 77 since 2015: Nawalparasi and Rukum were split, neither is in a pack). The snapshot
URL is pinned, so a rebuild reads the same polygons.
"""

from datetime import date
from pathlib import Path

import geopandas as gpd

from pipelines import store

NAME = "datameet_districts"
BASE = "https://raw.githubusercontent.com/datameet/maps/master/Districts/Census_2011"
PARTS = ("shp", "shx", "dbf", "prj")
STAMP = date(2011, 1, 1)  # the raw folder is dated by the census year, not the download day


def raw_folder() -> Path:
    return store.raw_dir(NAME, STAMP)


def fetch() -> list[Path]:
    """Download the shapefile parts not on disk yet. Returns the new files."""
    new = []
    for part in PARTS:
        name = f"2011_Dist.{part}"
        if (raw_folder() / name).exists():
            continue
        url = f"{BASE}/{name}"
        new.append(store.write_raw(NAME, STAMP, name, store.http_get(url).content, url))
    return new


def districts() -> gpd.GeoDataFrame:
    """All districts, in EPSG:4326, with geometries made valid."""
    path = raw_folder() / "2011_Dist.shp"
    if not path.exists():
        raise FileNotFoundError(f"{path} missing: run python -m regions.build --fetch")
    table = gpd.read_file(path)
    table = table.set_crs(4326) if table.crs is None else table.to_crs(4326)
    table["geometry"] = table.geometry.make_valid()
    return table


GB_NAME = "geoboundaries"
GB_URL = {
    "NPL": "https://www.geoboundaries.org/data/snapshots/1c423398df24ddf6e730b116567d2181c9782778"
    "d0459c3f3b76ca2f9f12b6bc/gbOpen/NPL/ADM2/geoBoundaries-NPL-ADM2.geojson",
}
GB_STAMP = date(2024, 12, 11)  # the source's update date, so the raw folder does not move


def geoboundary_path(country: str) -> Path:
    return store.raw_dir(GB_NAME, GB_STAMP) / f"geoBoundaries-{country}-ADM2.geojson"


def fetch_geoboundaries(country: str) -> Path:
    path = geoboundary_path(country)
    if not path.exists():
        url = GB_URL[country]
        store.write_raw(GB_NAME, GB_STAMP, path.name, store.http_get(url).content, url)
    return path


def geoboundary_units(country: str, units) -> gpd.GeoDataFrame:
    """unit_id, name, lgd_code, lgd_verified, census_state, geometry, as admin_units gives."""
    table = gpd.read_file(fetch_geoboundaries(country)).to_crs(4326)
    table["geometry"] = table.geometry.make_valid()
    rows = []
    for unit in units:
        match = table[table["shapeName"] == unit.boundary_name]
        if len(match) != 1:
            raise ValueError(f"{country} district {unit.boundary_name!r} not found once")
        rows.append({"unit_id": f"{country[:2]}-{unit.name}"[:16], "name": unit.name,
                     "lgd_code": None, "lgd_verified": False, "census_state": None,
                     "geometry": match.iloc[0].geometry})  # fmt: skip
    return gpd.GeoDataFrame(rows, geometry="geometry", crs=4326)

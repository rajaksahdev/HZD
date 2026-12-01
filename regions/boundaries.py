"""District boundaries for the region packs (Stage 26).

Source: DataMeet, India district map (Census 2011 districts), shapefile, CC BY 2.5 IN
(https://github.com/datameet/maps/tree/master/Districts/Census_2011). The four shapefile parts
are saved unchanged to the raw zone, each logged with its SHA-256 in data/raw/manifest.jsonl.

LGD codes are not in this file. The Local Government Directory only serves its lists behind a
captcha, so no LGD code is downloaded or guessed here: a pack may name a code in region.yaml,
marked verified or not.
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

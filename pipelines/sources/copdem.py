"""Copernicus DEM GLO-30 for a whole pack bbox (Stage 27b), the input of the terrain layers.

Read as a window from the public tiles on the AWS open-data mirror
(copernicus-dem-30m.s3.amazonaws.com); sea tiles don't exist and are skipped. Saved once as
data/raw/dem/copdem30_<pack>_bbox.tif with its checksum. Stage 26's elevation statistics use the
pack's area window (copdem30_<pack>.tif); this one is the full bbox, which HAND needs.
"""

from pathlib import Path

from pipelines import catalog
from regions import build

TITLE = "Copernicus DEM GLO-30 (30 m surface heights)"
URL = "https://copernicus-dem-30m.s3.amazonaws.com/"
LICENCE = (
    "Copernicus DEM licence: free use with attribution "
    "(© DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018, provided under "
    "COPERNICUS by the European Union and ESA); confirm wording"
)


def path(pack) -> Path:
    return build.dem_path(f"{pack.name}_bbox")


def fetch(pack) -> Path:
    return build.fetch_dem(f"{pack.name}_bbox", pack.bbox)


def ingest(pack, engine=None) -> dict:
    p = fetch(pack)
    catalog.record(
        "copdem",
        title=TITLE,
        url=URL,
        licence=LICENCE,
        date_range="TanDEM-X acquisitions 2011-2015 (one surface, no dates per pixel)",
        variables=["elevation (m, surface model: buildings and trees included)"],
        files=[p],
        region=pack.name,
    )
    return {"file": p.name, "mb": round(p.stat().st_size / 1e6, 1)}

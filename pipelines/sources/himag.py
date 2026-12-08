"""Hi-MAG: annual glacial lake outlines for High Mountain Asia, 2008-2017 (Stage 32b).

python -m pipelines.ingest --region sikkim --source himag

One zip on Zenodo (record 4275164, version 3.0, 58.7 MB, no account), one ESRI shapefile per
year (Hi_MAG_database_2008.shp ... 2017.shp) in an Albers equal-area projection (ESRI:102025),
lakes mapped from Landsat at 30 m. Fields: GL_ID (from the lake's position, e.g.
GL088195E27912N), GL_Type (proglacial, supraglacial, unconnected...), GL_Area (m2), GL_Elev (m),
GL_Year, GL_SubR, Distance (m to the glacier).

The zip is downloaded once into the raw zone and checked against Zenodo's MD5. For a pack, every
lake whose inside point falls in the pack's bbox is kept, from all ten years, grouped by GL_ID:
the outline of the year it was largest, its largest area, the years it was seen and the last
year. Written to data/processed/himag/<pack>.geojson (WGS 84). Lakes that formed after 2017 are
missing, and small lakes can be missed in a year (clouds, snow, ice): the Chorabari lake above
Kedarnath is in no year.
"""

import hashlib
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import geopandas as gpd
import pandas as pd

from api.config import settings
from pipelines import catalog, store

NAME = "himag"
URL = "https://zenodo.org/records/4275164/files/Hi-MAG%20database.zip?download=1"
FILENAME = "Hi-MAG_database.zip"
MD5 = "abd64cb0a4a3584954e6ba1c04465c94"  # Zenodo's checksum for version 3.0
YEARS = tuple(range(2008, 2018))
TITLE = "Hi-MAG annual glacial lake database, High Mountain Asia 2008-2017 (version 3.0)"
LICENCE = "CC BY 4.0 (Zenodo record 4275164)"
CITATION = (
    "Chen et al. (2021), Annual 30 m dataset for glacial lakes in High Mountain Asia from 2008 "
    "to 2017, Earth Syst. Sci. Data 13, 741-766, doi:10.5194/essd-13-741-2021; data "
    "doi:10.5281/zenodo.4275164"
)
COLUMNS = ["gl_id", "lake_type", "area_m2", "elev_m", "year_largest", "last_year", "years_seen"]


def latest() -> Path | None:
    files = sorted(settings.raw_dir.glob(f"{NAME}/*/*/*/{FILENAME}"))
    return files[-1] if files else None


def md5(path: Path) -> str:
    h = hashlib.md5()  # noqa: S324 - Zenodo publishes MD5; SHA-256 is logged as well
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch(stream=store.stream_raw) -> Path:
    """The zip in the raw zone (downloaded once), checked against Zenodo's MD5."""
    path = latest()
    if path is None:
        path = stream(NAME, datetime.now(UTC).date(), FILENAME, URL)
    if md5(path) != MD5:
        raise ValueError(f"{path}: MD5 does not match Zenodo's ({MD5})")
    return path


def read_year(zip_path: Path, year: int) -> gpd.GeoDataFrame:
    with zipfile.ZipFile(zip_path) as z:
        member = next(n for n in z.namelist() if n.endswith(f"_{year}.shp"))
    return gpd.read_file(f"zip://{Path(zip_path).as_posix()}!{member}")


def lakes(years: dict[int, gpd.GeoDataFrame], bbox) -> gpd.GeoDataFrame:
    """Lakes inside bbox (min_lon, min_lat, max_lon, max_lat) over the given years, one row per
    GL_ID (pure: no network, no files)."""
    min_lon, min_lat, max_lon, max_lat = bbox
    parts = []
    for year, g in years.items():
        g = g.to_crs(4326)
        g = g.assign(geometry=g.geometry.force_2d())
        p = g.geometry.representative_point()
        inside = (p.x >= min_lon) & (p.x <= max_lon) & (p.y >= min_lat) & (p.y <= max_lat)
        g = g[inside & g["GL_Area"].gt(0)]
        parts.append(g.assign(year=year))
    if not parts:
        return gpd.GeoDataFrame(columns=[*COLUMNS, "geometry"], geometry="geometry", crs=4326)
    allyears = pd.concat(parts, ignore_index=True)
    largest = allyears.sort_values(["GL_ID", "GL_Area"], ascending=[True, False])
    largest = largest.drop_duplicates("GL_ID")
    seen = allyears.groupby("GL_ID")["year"].agg(["count", "max"])
    out = gpd.GeoDataFrame(
        {
            "gl_id": largest["GL_ID"].to_numpy(),
            "lake_type": largest["GL_Type"].to_numpy(),
            "area_m2": largest["GL_Area"].round(0).to_numpy(),
            "elev_m": largest["GL_Elev"].to_numpy(),
            "year_largest": largest["year"].to_numpy(),
            "last_year": seen.loc[largest["GL_ID"], "max"].to_numpy(),
            "years_seen": seen.loc[largest["GL_ID"], "count"].to_numpy(),
        },
        geometry=largest.geometry.to_numpy(),
        crs=4326,
    )
    return out.sort_values("area_m2", ascending=False).reset_index(drop=True)


def out_path(pack: str) -> Path:
    return settings.processed_dir / NAME / f"{pack}.geojson"


def load(pack: str) -> gpd.GeoDataFrame:
    return gpd.read_file(out_path(pack))


def ingest(pack, engine=None) -> dict:
    zip_path = fetch()
    catalog.record(
        NAME, title=TITLE, url=URL, licence=LICENCE, citation=CITATION,
        date_range="2008-2017 (annual)", files=[zip_path],
        variables=["glacial lake outline", "area (m2)", "elevation (m)", "lake type"],
    )  # fmt: skip
    table = lakes({y: read_year(zip_path, y) for y in YEARS}, pack.bbox)
    path = out_path(pack.name)
    path.parent.mkdir(parents=True, exist_ok=True)
    table.to_file(path, driver="GeoJSON")
    return {
        "lakes": len(table),
        "over_0.1_km2": int((table["area_m2"] >= 100_000).sum()),
        "largest_km2": round(float(table["area_m2"].max()) / 1e6, 2) if len(table) else None,
    }

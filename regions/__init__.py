"""Region packs (Stage 26): one folder per region, regions/<name>/region.yaml.

A pack says where HazardLens works (bbox and the admin polygons that define its H3 cells), which
hazards, languages and sources apply there, and which admin layers its cells are mapped to.
python -m regions.build --region NAME builds the pack's cells in PostGIS.
"""

import hashlib
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ROOT = Path(__file__).parent
Hazard = Literal["flood", "heat", "landslide", "glof"]
Language = Literal["en", "hi", "mr"]  # the languages with templates (Stage 16)
Source = Literal[
    "imd", "openmeteo", "tide", "chirps", "sachet", "copdem", "glofas", "era5", "single_runs",
    "imerg", "himag", "imd_rt", "ensemble", "osm_buildings",
]  # fmt: skip
Country = Literal["IND", "NPL"]  # ISO3; picks the population file and who issues warnings


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class DistrictUnit(_Strict):
    census: int | None = Field(None, gt=0)  # Census 2011 district code (DataMeet `censuscode`)
    boundary_name: str | None = None  # geoBoundaries `shapeName` (outside India, Stage 30b)
    name: str
    lgd: int | None = None  # only with a source; see lgd_note
    lgd_verified: bool = False
    lgd_note: str | None = None

    @model_validator(mode="after")
    def _one_key(self):
        if (self.census is None) == (self.boundary_name is None):
            raise ValueError("a district has a census code or a boundary_name, not both")
        return self


class AdminLayer(_Strict):
    layer: Literal["ward", "district"]
    source: Literal["wards_table", "datameet_districts", "geoboundaries"]
    units: list[DistrictUnit] = []  # districts: which ones belong to the pack

    @model_validator(mode="after")
    def _units_for_districts(self):
        if self.layer == "district" and not self.units:
            raise ValueError("a district layer lists its districts")
        key = "boundary_name" if self.source == "geoboundaries" else "census"
        if any(getattr(u, key) is None for u in self.units):
            raise ValueError(f"{self.source} districts are named by {key}")
        return self


class H3Settings(_Strict):
    cells: list[Literal[7, 8]] = [7, 8]
    query_res: Literal[4, 5, 6] = 5  # weather queried once per cell of this resolution (27a)


class OsmSettings(_Strict):
    # the smallest Geofabrik India extract holding the pack (Stage 27b)
    geofabrik_zone: Literal[
        "western-zone", "central-zone", "northern-zone", "southern-zone", "eastern-zone",
        "north-eastern-zone", "nepal",
    ]  # fmt: skip


class HandSettings(_Strict):
    stream_km2: float = Field(1.0, gt=0, le=100)  # drainage area where a stream starts (27b)


class RegionPack(_Strict):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{1,31}$")
    title: str
    country: Country = "IND"
    timezone: Literal["Asia/Kolkata"] = "Asia/Kolkata"  # days are IST days in every pack
    bbox: tuple[float, float, float, float]  # min_lon, min_lat, max_lon, max_lat
    hazards: list[Hazard] = Field(min_length=1)
    languages: list[Language] = Field(min_length=1)
    sources: list[Source] = Field(min_length=1)
    blocked_sources: dict[Source, str] = {}  # source -> what is needed (docs/NEEDS_FROM_ME.md)
    h3: H3Settings = H3Settings()
    osm: OsmSettings | None = None
    hand: HandSettings = HandSettings()
    population: Literal["worldpop", "hrsl"] = "worldpop"  # people per cell (27b, 27a)
    area_layer: Literal["ward", "district"]  # the layer whose polygons define the cells
    admin_layers: list[AdminLayer] = Field(min_length=1)

    @field_validator("bbox")
    @classmethod
    def _bbox_in_india(cls, b):
        min_lon, min_lat, max_lon, max_lat = b
        if not (min_lon < max_lon and min_lat < max_lat):
            raise ValueError("bbox must be min_lon, min_lat, max_lon, max_lat")
        if not (60 <= min_lon and max_lon <= 100 and 5 <= min_lat and max_lat <= 40):
            raise ValueError("bbox is outside the India window (60-100 E, 5-40 N)")
        return b

    @model_validator(mode="after")
    def _area_layer_present(self):
        if self.area_layer not in {a.layer for a in self.admin_layers}:
            raise ValueError(f"area_layer {self.area_layer!r} is not one of the admin layers")
        return self

    def layer(self, name: str) -> AdminLayer:
        return next(a for a in self.admin_layers if a.layer == name)


def path(name: str) -> Path:
    return ROOT / name / "region.yaml"


def names() -> list[str]:
    return sorted(p.parent.name for p in ROOT.glob("*/region.yaml"))


def parse(text: str) -> RegionPack:
    return RegionPack.model_validate(yaml.safe_load(text))


def load(name: str) -> RegionPack:
    if name not in names():
        raise ValueError(f"unknown region {name!r}; choose from {names()}")
    pack = parse(path(name).read_text(encoding="utf-8"))
    if pack.name != name:
        raise ValueError(f"{path(name)} says name {pack.name!r}")
    return pack


def sha256(name: str) -> str:
    return hashlib.sha256(path(name).read_bytes()).hexdigest()

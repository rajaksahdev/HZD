"""Stage 32b: Hi-MAG glacial lake adapter (pipelines/sources/himag.py), offline."""

import dataclasses
import hashlib
import json
import zipfile

import geopandas as gpd
import pytest
import requests
from shapely.geometry import Polygon, box

from pipelines import catalog, store
from pipelines.sources import himag

ALBERS = "ESRI:102025"  # the projection of the real shapefiles
BBOX = (88.0, 27.0, 89.0, 28.2)  # Sikkim-like


def lake(lon: float, lat: float, size: float = 0.004) -> Polygon:
    return box(lon, lat, lon + size, lat + size)


def year_frame(year: int, rows: list[tuple]) -> gpd.GeoDataFrame:
    """rows: (gl_id, lon, lat, area_m2, type), as the real attribute table."""
    g = gpd.GeoDataFrame(
        {
            "Distance": [0.0] * len(rows),
            "GL_Type": [r[4] for r in rows],
            "GL_Area": [r[3] for r in rows],
            "GL_Year": [year] * len(rows),
            "GL_Elev": [5000] * len(rows),
            "GL_SubR": ["Eastern Himalaya"] * len(rows),
            "GL_Peri": [400.0] * len(rows),
            "GL_ID": [r[0] for r in rows],
        },
        geometry=[lake(r[1], r[2]) for r in rows],
        crs=4326,
    )
    return g.to_crs(ALBERS)


YEARS = {
    2016: [("GL088195E27912N", 88.195, 27.912, 1_200_000.0, "proglacial lake"),
           ("GL090000E28000N", 90.0, 28.0, 50_000.0, "proglacial lake")],  # outside the bbox
    2017: [("GL088195E27912N", 88.195, 27.912, 1_259_485.0, "proglacial lake"),
           ("GL088500E27800N", 88.5, 27.8, 20_000.0, "supraglacial lake")],
}  # fmt: skip


@pytest.fixture
def fixture_zip(tmp_path):
    """A zip laid out as Zenodo's: 'Hi-MAG database/Hi_MAG_database_<year>.shp' and friends."""
    folder = tmp_path / "build"
    folder.mkdir()
    path = tmp_path / "Hi-MAG_database.zip"
    with zipfile.ZipFile(path, "w") as z:
        for year, rows in YEARS.items():
            shp = folder / f"Hi_MAG_database_{year}.shp"
            year_frame(year, rows).to_file(shp)
            for part in folder.glob(f"Hi_MAG_database_{year}.*"):
                z.write(part, f"Hi-MAG database/{part.name}")
    return path


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    s = dataclasses.replace(store.settings, data_dir=tmp_path / "data")
    for module in (store, himag, catalog):
        monkeypatch.setattr(module, "settings", s)
    monkeypatch.setattr(requests, "get", lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("network used")))  # fmt: skip
    return s


def test_lakes_inside_the_bbox_one_row_per_lake_at_its_largest(fixture_zip):
    years = {y: himag.read_year(fixture_zip, y) for y in YEARS}
    out = himag.lakes(years, BBOX)
    assert list(out["gl_id"]) == ["GL088195E27912N", "GL088500E27800N"]  # largest first
    lhonak = out.iloc[0]
    assert lhonak["area_m2"] == 1_259_485 and lhonak["year_largest"] == 2017
    assert lhonak["years_seen"] == 2 and lhonak["last_year"] == 2017
    assert out.crs.to_epsg() == 4326 and not out.geometry.has_z.any()
    c = lhonak.geometry.representative_point()
    assert c.x == pytest.approx(88.197, abs=0.003) and c.y == pytest.approx(27.914, abs=0.003)


def test_no_lakes_gives_an_empty_table(fixture_zip):
    years = {y: himag.read_year(fixture_zip, y) for y in YEARS}
    assert himag.lakes(years, (70.0, 10.0, 71.0, 11.0)).empty


def fake_stream(content: bytes):
    calls = []

    def stream(source, day, name, url):
        calls.append(url)
        return store.write_raw(source, day, name, content, url)

    return stream, calls


def test_fetch_downloads_once_logs_it_and_checks_zenodos_md5(fixture_zip, sandbox, monkeypatch):
    content = fixture_zip.read_bytes()
    monkeypatch.setattr(himag, "MD5", hashlib.md5(content).hexdigest())
    stream, calls = fake_stream(content)
    first = himag.fetch(stream=stream)
    second = himag.fetch(stream=stream)
    assert first == second and len(calls) == 1
    log = [json.loads(x) for x in (sandbox.raw_dir / "manifest.jsonl").read_text().splitlines()]
    assert len(log) == 1 and log[0]["sha256"] == store.sha256(first)


def test_a_file_that_does_not_match_zenodos_md5_is_refused(fixture_zip, sandbox):
    stream, _ = fake_stream(fixture_zip.read_bytes())
    with pytest.raises(ValueError, match="MD5"):
        himag.fetch(stream=stream)


def test_ingest_writes_the_pack_file_and_a_clean_catalogue_entry(
    fixture_zip, sandbox, monkeypatch, tmp_path
):
    from datetime import date

    import regions

    raw = store.write_raw("himag", date(2026, 12, 7), himag.FILENAME, fixture_zip.read_bytes(),
                          himag.URL)  # fmt: skip
    monkeypatch.setattr(himag, "fetch", lambda: raw)
    monkeypatch.setattr(himag, "YEARS", tuple(YEARS))
    cat = tmp_path / "catalog.yaml"
    real = catalog.record
    monkeypatch.setattr(himag.catalog, "record", lambda *a, **k: real(*a, **{**k, "path": cat}))
    pack = regions.load("sikkim")
    info = himag.ingest(pack)
    assert info["lakes"] == 2 and info["over_0.1_km2"] == 1
    assert himag.load("sikkim")["gl_id"].tolist() == ["GL088195E27912N", "GL088500E27800N"]
    assert catalog.problems(catalog.load(path=cat)) == []

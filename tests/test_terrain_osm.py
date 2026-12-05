"""Terrain (HAND), OpenStreetMap, population and the data catalogue (Stage 27b).

Offline tests never touch the network: synthetic DEMs, a hand-written OSM file, small grids.
The data checks at the end read the real packs in the database and skip when the database is
not running or a pack's 27b ingest has not been run.
"""

import dataclasses
import json
from pathlib import Path

import numpy as np
import pytest
import requests
from rasterio.crs import CRS
from rasterio.transform import from_origin
from shapely.geometry import box
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

import regions
from pipelines import catalog, ingest, store, terrain
from pipelines.sources import osm_geofabrik as osm
from pipelines.sources import worldpop


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("network used in a test")

    monkeypatch.setattr(requests, "get", refuse)
    monkeypatch.setattr(requests.Session, "request", refuse)


@pytest.fixture
def tmp_data(monkeypatch, tmp_path):
    """settings.data_dir pointed at tmp_path for store and catalog."""
    s = dataclasses.replace(store.settings, data_dir=tmp_path)
    monkeypatch.setattr(store, "settings", s)
    monkeypatch.setattr(catalog, "settings", s)
    return s


# --- Terrain ---------------------------------------------------------------------------------

STEP = 1 / 3600  # 1 arc-second, about 31 m


def _valley(n: int = 60, side_slope: float = 0.5, down: float = 0.05):
    """A V-shaped valley along the middle column, falling to the south."""
    rows, cols = np.mgrid[0:n, 0:n]
    dem = 100.0 + side_slope * np.abs(cols - n // 2) * 30 + down * (n - rows) * 30
    return dem.astype("float32"), from_origin(78.0, 30.0, STEP, STEP)


def test_hand_is_height_above_the_valley_floor():
    dem, transform = _valley()
    out = terrain.derive(dem, transform, CRS.from_epsg(4326), stream_km2=0.05)
    hand, streams = out["hand"], out["streams"].astype(bool)
    mid = dem.shape[1] // 2
    assert streams[10:-2, mid].all(), "the valley floor is a stream"
    # pysheds leaves the one-pixel border of the window without HAND (no flow direction there);
    # every pack's DEM window is its bbox, wider than its area, so no cell depends on it
    inner = np.zeros(dem.shape, bool)
    inner[1:-1, 1:-1] = True
    assert np.isfinite(hand[inner]).all() and np.isnan(hand[~inner]).all()
    assert np.nanmin(hand) >= 0
    assert np.allclose(hand[streams & inner], 0, atol=1e-3)
    # a pixel k columns from the floor drains sideways to it: HAND ~ its height above the floor
    row, k = 30, 10
    expected = dem[row, mid + k] - dem[row, mid]
    assert hand[row, mid + k] == pytest.approx(expected, rel=0.15)
    assert hand[row, mid + 20] > hand[row, mid + 10] > hand[row, mid + 2]


def test_hand_keeps_missing_pixels_missing():
    dem, transform = _valley()
    dem[:5, :5] = np.nan
    out = terrain.derive(dem, transform, CRS.from_epsg(4326), stream_km2=0.05)
    assert np.isnan(out["hand"][:5, :5]).all()
    assert np.isnan(out["dem_filled"][:5, :5]).all()


def test_sea_mask_counts_only_low_ground_touching_the_edge():
    dem = np.full((20, 20), 10.0)
    dem[:, :3] = 0.0  # sea along the west edge
    dem[8:12, 8:12] = 0.0  # inland low ground (a lake bed or a dip)
    sea = terrain.sea_mask(dem)
    assert sea[:, :3].all()
    assert not sea[8:12, 8:12].any()


def test_pixel_area_at_the_equator_and_at_30_degrees():
    at_equator = terrain.pixel_km2(from_origin(0, 0.5 / 3600, STEP, STEP), 1)
    assert at_equator == pytest.approx((111.32 / 3600) ** 2, rel=1e-3)
    at_30 = terrain.pixel_km2(from_origin(78, 30 + 0.5 / 3600, STEP, STEP), 1)
    assert at_30 == pytest.approx(at_equator * np.cos(np.radians(30)), rel=1e-3)


def test_terrain_layers_written_and_read_back(monkeypatch, tmp_path):
    monkeypatch.setattr(terrain, "out_dir", lambda pack: tmp_path / pack)
    dem, transform = _valley(30)
    layers = terrain.derive(dem, transform, CRS.from_epsg(4326), stream_km2=0.02)
    paths = terrain.save("demo", layers, transform, CRS.from_epsg(4326))
    assert {p.name for p in paths} == {f"{n}.tif" for n in terrain.OUTPUTS} | {"rivers.geojson"}
    hand, t = terrain.read("demo", "hand")
    assert t == transform
    assert np.allclose(hand, layers["hand"], equal_nan=True)


# --- OpenStreetMap ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("tags", "expected"),
    [
        ({"amenity": "hospital"}, "hospital"),
        ({"healthcare": "hospital"}, "hospital"),
        ({"amenity": "school"}, "school"),
        ({"amenity": "community_centre"}, "community_hall"),
        ({"emergency": "assembly_point"}, "assembly_point"),
        ({"emergency": "shelter"}, "shelter"),
        ({"amenity": "shelter"}, "shelter"),
        ({"amenity": "shelter", "shelter_type": "public_transport"}, None),
        ({"amenity": "shelter", "shelter_type": "picnic_shelter"}, None),
        ({"amenity": "clinic"}, None),
        ({}, None),
    ],
)
def test_safe_place_categories(tags, expected):
    assert osm.category(tags) == expected


def test_water_kinds():
    assert osm.water_kind({"waterway": "river"}) == "river"
    assert osm.water_kind({"waterway": "drain"}) == "drain"
    assert osm.water_kind({"natural": "coastline"}) == "coastline"
    assert osm.water_kind({"waterway": "dam"}) is None
    assert osm.wanted({"highway": "residential"})
    assert not osm.wanted({"building": "yes"})


OSM_XML = """<?xml version='1.0' encoding='UTF-8'?>
<osm version="0.6" generator="pytest">
  <node id="1" version="1" lat="19.05" lon="72.85"/>
  <node id="2" version="1" lat="19.05" lon="72.95"/>
  <node id="3" version="1" lat="19.05" lon="73.20"/>
  <node id="4" version="1" lat="19.10" lon="73.25"/>
  <node id="10" version="1" lat="19.06" lon="72.86"><tag k="amenity" v="hospital"/>
    <tag k="name" v="Inside Hospital"/></node>
  <node id="11" version="1" lat="19.06" lon="73.30"><tag k="amenity" v="hospital"/></node>
  <node id="12" version="1" lat="19.07" lon="72.87"><tag k="amenity" v="shelter"/>
    <tag k="shelter_type" v="public_transport"/></node>
  <node id="20" version="1" lat="19.08" lon="72.88"/>
  <node id="21" version="1" lat="19.08" lon="72.89"/>
  <node id="22" version="1" lat="19.09" lon="72.89"/>
  <node id="23" version="1" lat="19.09" lon="72.88"/>
  <way id="100" version="1"><nd ref="1"/><nd ref="2"/><nd ref="3"/>
    <tag k="highway" v="primary"/><tag k="name" v="Edge Road"/></way>
  <way id="101" version="1"><nd ref="3"/><nd ref="4"/><tag k="highway" v="primary"/></way>
  <way id="102" version="1"><nd ref="1"/><nd ref="2"/><tag k="waterway" v="drain"/></way>
  <way id="103" version="1"><nd ref="1"/><nd ref="2"/><tag k="building" v="yes"/></way>
  <way id="104" version="1"><nd ref="20"/><nd ref="21"/><nd ref="22"/><nd ref="23"/>
    <nd ref="20"/><tag k="amenity" v="school"/><tag k="name" v="Area School"/></way>
</osm>
"""
BBOX = (72.80, 19.00, 73.00, 19.20)


@pytest.fixture
def clipped(tmp_path):
    source = tmp_path / "zone.osm"
    source.write_text(OSM_XML, encoding="utf-8")
    out = tmp_path / "pack.osm.pbf"
    counts = osm.clip(source, out, BBOX)
    return counts, osm.features(out)


def test_clip_keeps_wanted_objects_touching_the_bbox(clipped):
    counts, feats = clipped
    roads = {r["osm_id"]: r for r in feats["roads"]}
    assert set(roads) == {100}, "the road crossing the edge is kept, the one outside is not"
    assert {p["name"] for p in feats["pois"]} == {"Inside Hospital", "Area School"}
    assert [w["kind"] for w in feats["water"]] == ["drain"]
    assert counts["ways"] == 3  # road 100, drain 102, school 104 (not the building)


def test_roads_crossing_the_edge_stay_whole(clipped):
    from shapely import wkb

    _, feats = clipped
    line = wkb.loads(feats["roads"][0]["g"])
    assert len(line.coords) == 3
    assert max(x for x, _ in line.coords) == pytest.approx(73.20)


def test_area_pois_become_a_point_inside(clipped):
    from shapely import wkb

    _, feats = clipped
    school = next(p for p in feats["pois"] if p["category"] == "school")
    assert school["osm_type"] == "w" and school["osm_id"] == 104
    assert box(72.88, 19.08, 72.89, 19.09).contains(wkb.loads(school["g"]))
    assert json.loads(school["tags"])["amenity"] == "school"


# --- Population ------------------------------------------------------------------------------


def test_population_sums_pixels_inside_cell_and_area():
    values = np.ones((4, 4), dtype="float32") * 10
    values[0, 0] = -99999  # nodata
    values[0, 1] = -5  # impossible
    values[3, 3] = np.nan
    transform = from_origin(0, 4, 1, 1)
    cells = {"left": box(0, 0, 2, 4), "right": box(2, 0, 4, 4)}
    area = box(0, 0, 4, 3)  # the top row is outside the pack's area
    found = worldpop.population(values, transform, -99999, cells, area)
    assert found == {"left": 60.0, "right": 50.0}


def test_population_of_an_empty_cell_is_left_out():
    values = np.zeros((2, 2), dtype="float32")
    found = worldpop.population(values, from_origin(0, 2, 1, 1), None,
                                {"a": box(0, 0, 2, 2), "far": box(10, 10, 11, 11)},
                                box(0, 0, 2, 2))  # fmt: skip
    assert found == {"a": 0.0}


# --- Catalogue and downloads -----------------------------------------------------------------


def test_catalog_records_files_by_path_and_hash(tmp_data, tmp_path):
    raw = tmp_data.raw_dir / "demo"
    raw.mkdir(parents=True)
    f = raw / "a.bin"
    f.write_bytes(b"hello")
    cat = tmp_path / "catalog.yaml"
    meta = {"title": "Demo", "url": "https://example.org/", "licence": "CC BY 4.0",
            "date_range": "2025", "variables": ["x"], "path": cat}  # fmt: skip
    catalog.record("demo", files=[f], region="mumbai", **meta)
    f.write_bytes(b"hello again")
    entry = catalog.record("demo", files=[f], **meta)
    assert len(entry["files"]) == 1, "the same path is updated, not added twice"
    assert entry["files"][0]["path"] == "demo/a.bin"
    assert entry["files"][0]["sha256"] == store.sha256(f)
    assert catalog.problems(catalog.load(cat)) == []
    assert cat.read_text(encoding="utf-8").startswith("# HazardLens data catalogue")


def test_catalog_problems_name_what_is_missing():
    data = {"sources": {"x": {"title": "X", "files": [{"path": "p", "sha256": "abc"}]}}}
    found = catalog.problems(data)
    assert "x: no licence" in found and "x: no url" in found
    assert "x: p has no SHA-256" in found


def test_data_log_table_is_replaced_not_appended(tmp_path):
    log = tmp_path / "data_log.md"
    log.write_text("# Data log\n\nOld rows stay.\n", encoding="utf-8")
    data = {
        "sources": {
            "demo": {
                "title": "Demo",
                "variables": ["x"],
                "licence": "L",
                "date_range": "2025",
                "files": [{"bytes": 2_000_000}],
            }
        }
    }
    catalog.render_data_log(data, log)
    text_ = catalog.render_data_log(data, log)
    assert text_.count(catalog.START) == 1 and "Old rows stay." in text_
    assert "| 1 | 2.0 MB |" in text_


def test_the_committed_catalog_is_complete():
    data = catalog.load()
    assert {"copdem", "osm_geofabrik", "worldpop"} <= set(data["sources"])
    assert catalog.problems(data) == []


class _Resp:
    def __init__(self, status, body=b""):
        self.status_code, self.body = status, body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code), response=self)

    def iter_content(self, size):
        yield self.body


def test_stream_raw_retries_server_errors_then_saves(tmp_data, monkeypatch):
    answers = [_Resp(503), _Resp(429), _Resp(200, b"data")]
    monkeypatch.setattr(store.requests, "get", lambda *a, **k: answers.pop(0))
    monkeypatch.setattr(store.time, "sleep", lambda s: None)
    from datetime import date

    path = store.stream_raw("demo", date(2026, 12, 2), "f.bin", "https://example.org/f")
    assert path.read_bytes() == b"data" and not answers
    assert not list(path.parent.glob("*.part"))
    manifest = (tmp_data.raw_dir / store.MANIFEST).read_text(encoding="utf-8")
    assert '"source": "demo"' in manifest
    with pytest.raises(FileExistsError):
        store.stream_raw("demo", date(2026, 12, 2), "f.bin", "https://example.org/f")


def test_stream_raw_gives_up_on_not_found(tmp_data, monkeypatch):
    calls = []
    monkeypatch.setattr(store.requests, "get", lambda *a, **k: calls.append(1) or _Resp(404))
    from datetime import date

    with pytest.raises(requests.HTTPError):
        store.stream_raw("demo", date(2026, 12, 2), "g.bin", "https://example.org/g")
    assert len(calls) == 1
    assert not list(Path(tmp_data.raw_dir).rglob("g.bin*"))


def test_ingest_needs_a_region_and_source_or_check():
    with pytest.raises(SystemExit):
        ingest.main([])
    with pytest.raises(SystemExit):
        ingest.main(["--region", "mumbai"])


@pytest.mark.parametrize("name", ["mumbai", "uttarakhand_alaknanda"])
def test_packs_name_their_osm_zone(name):
    pack = regions.load(name)
    assert pack.osm is not None
    assert pack.hand.stream_km2 > 0


# --- Data checks on the real packs ------------------------------------------------------------


@pytest.fixture(scope="module")
def db():
    from api.db import engine

    try:
        with engine.connect() as c:
            c.execute(text("SELECT 1"))
    except OperationalError:
        pytest.skip("database not running")
    return engine


def _ingested(db, pack: str) -> bool:
    with db.connect() as c:
        return bool(
            c.execute(
                text(
                    "SELECT count(*) FROM region_cells rc JOIN cells c USING (cell_id) "
                    "WHERE rc.region_id = :r AND c.population IS NOT NULL"
                ),
                {"r": pack},
            ).scalar()
        )


@pytest.mark.parametrize("name", ["mumbai", "uttarakhand_alaknanda"])
def test_pack_data_checks(db, name):
    if not _ingested(db, name):
        pytest.skip(f"run python -m pipelines.ingest --region {name} --source all")
    rows = {r[0]: r[1:] for r in ingest.check()}
    cells, missing, hospitals, schools, people = rows[name]
    assert missing / cells < 0.01, "HAND for at least 99% of land cells"
    assert hospitals > 10 and schools > 10
    assert people > 100_000
    with db.connect() as c:
        bad = c.execute(
            text(
                "SELECT count(*) FROM cells c JOIN region_cells rc USING (cell_id) "
                "WHERE rc.region_id = :r AND (c.hand_min_m < 0 OR c.hand_min_m > c.hand_mean_m "
                "OR c.population < 0)"
            ),
            {"r": name},
        ).scalar()
        assert bad == 0
        outside = c.execute(
            text(
                "SELECT count(*) FROM osm_pois p JOIN regions g USING (region_id) "
                "WHERE p.region_id = :r AND NOT ST_Intersects(p.geometry, "
                "ST_Expand(ST_Envelope(g.bbox), 0.05))"
            ),
            {"r": name},
        ).scalar()
        assert outside == 0


def test_migration_002_recorded_once(db):
    with db.connect() as c:
        n = c.execute(
            text("SELECT count(*) FROM schema_migrations WHERE name LIKE '002_%'")
        ).scalar()
    assert n == 1

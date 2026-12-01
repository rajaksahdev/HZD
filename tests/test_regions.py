"""Region packs and the H3 grid (Stage 26).

Offline tests never touch the network. The DB tests need the database with the 24 wards loaded;
they build a separate pack id (`pytest_mumbai`, ward layer only, no DEM) and remove it after.
"""

import math
import random

import h3
import numpy as np
import pytest
import requests
from rasterio.transform import from_origin
from shapely.geometry import Point, box
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

import regions
from regions import build

# --- Offline ---------------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("network used in a test")

    monkeypatch.setattr(requests, "get", refuse)
    monkeypatch.setattr(requests.Session, "request", refuse)


@pytest.mark.parametrize("name", ["mumbai", "uttarakhand_alaknanda"])
def test_both_packs_load(name):
    pack = regions.load(name)
    assert pack.name == name
    assert pack.h3.cells == [7, 8]
    assert pack.area_layer in {a.layer for a in pack.admin_layers}


def test_uttarakhand_glofas_marked_blocked():
    assert "glofas" in regions.load("uttarakhand_alaknanda").blocked_sources


def test_no_unverified_lgd_code_claims_to_be_verified():
    for name in regions.names():
        for layer in regions.load(name).admin_layers:
            for unit in layer.units:
                if unit.lgd is not None and not unit.lgd_verified:
                    assert unit.lgd_note, f"{unit.name}: an unverified LGD code needs a note"


GOOD = """
name: demo
title: Demo
bbox: [72.7, 18.8, 73.1, 19.3]
hazards: [flood]
languages: [en]
sources: [imd]
area_layer: ward
admin_layers:
  - {layer: ward, source: wards_table}
"""


def test_minimal_pack_parses():
    assert regions.parse(GOOD).h3.query_res == 5


@pytest.mark.parametrize(
    "change",
    [
        ("sources: [imd]", "sources: [imd]\nsurprise: 1"),  # unknown key
        ("[72.7, 18.8, 73.1, 19.3]", "[73.1, 18.8, 72.7, 19.3]"),  # min > max
        ("[72.7, 18.8, 73.1, 19.3]", "[2.0, 48.0, 3.0, 49.0]"),  # not India
        ("hazards: [flood]", "hazards: [tsunami]"),
        ("languages: [en]", "languages: [ta]"),  # no templates in Tamil yet
        ("area_layer: ward", "area_layer: district"),  # not one of the layers
    ],
)
def test_bad_pack_refused(change):
    with pytest.raises(ValueError):
        regions.parse(GOOD.replace(*change))


def test_unknown_region_refused():
    with pytest.raises(ValueError, match="unknown region"):
        regions.load("atlantis")


def test_point_cell_contains_point_and_has_a_res7_parent():
    """H3 cells don't nest exactly: near a res-7 edge, a point's res-7 cell can differ from the
    parent of its res-8 cell. HazardLens defines a point's res-7 cell as the parent of its res-8
    cell (docs/regions.md), on the server and later on the phone."""
    rng = random.Random(26)
    for _ in range(200):
        lat, lon = rng.uniform(18.9, 19.3), rng.uniform(72.8, 73.0)
        cell = h3.latlng_to_cell(lat, lon, 8)
        assert build.cell_polygon(cell).buffer(1e-9).contains(Point(lon, lat))
        parent = h3.cell_to_parent(cell, 7)
        assert cell in h3.cell_to_children(parent, 8)
        assert build.cell_polygon(parent).distance(Point(lon, lat)) < 0.01  # within about 1 km


def test_cover_has_no_gaps():
    area = box(72.85, 19.00, 72.90, 19.04)  # about 5 x 4.5 km
    cells = build.cover(area, 8)
    hexes = [build.cell_polygon(c) for c in cells]
    for x in np.linspace(72.85, 72.90, 60):
        for y in np.linspace(19.00, 19.04, 60):
            assert any(h.buffer(1e-9).contains(Point(x, y)) for h in hexes), (x, y)
    assert all(h.intersects(area) for h in hexes)  # overlap only: no cell lies wholly outside


def test_cells_for_gives_parents():
    cells = build.cells_for(box(72.85, 19.00, 72.90, 19.04))
    assert {h3.cell_to_parent(c, 7) for c in cells[8]} == cells[7]
    assert all(h3.get_resolution(c) == 8 for c in cells[8])


def _plane_dem(tilt_deg: float, n: int = 60, lat0: float = 0.0):
    """A plane rising eastward at `tilt_deg`, 1 arc-second pixels, north-west corner at lat0."""
    px = 1 / 3600
    transform = from_origin(78.0, lat0, px, px)
    lat = lat0 - (np.arange(n) + 0.5) * px
    dx = px * build.M_PER_DEG * np.cos(np.radians(lat))
    x_m = np.arange(n)[None, :] * dx[:, None]
    return (x_m * math.tan(math.radians(tilt_deg))).astype("float64"), transform


@pytest.mark.parametrize("tilt", [5.0, 15.0, 30.0])
def test_slope_of_a_plane(tilt):
    dem, transform = _plane_dem(tilt)
    assert abs(np.median(build.slope_degrees(dem, transform)) - tilt) < 0.5


def test_zonal_stats_exact_on_a_known_grid():
    dem, transform = _plane_dem(15.0)
    west, east = box(78.0, -60 / 3600, 78.0 + 30 / 3600, 0), box(78.0 + 30 / 3600, -60 / 3600,
                                                                  78.0 + 60 / 3600, 0)  # fmt: skip
    stats = build.zonal_stats(dem, transform, {"w": west, "e": east})
    left = dem[:, :30]
    assert stats["w"]["elev_min_m"] == pytest.approx(left.min())
    assert stats["w"]["elev_max_m"] == pytest.approx(left.max())
    assert stats["w"]["elev_mean_m"] == pytest.approx(left.mean())
    assert stats["w"]["elev_p10_m"] == pytest.approx(np.percentile(left, 10))
    assert stats["w"]["elev_p90_m"] == pytest.approx(np.percentile(left, 90))
    assert stats["e"]["elev_mean_m"] > stats["w"]["elev_mean_m"]


def test_zonal_stats_respects_mask_and_nan():
    dem, transform = _plane_dem(10.0)
    dem[:5, :] = np.nan
    mask = np.zeros(dem.shape, bool)
    mask[:, :10] = True
    cell = box(78.0, -60 / 3600, 78.0 + 60 / 3600, 0)
    stats = build.zonal_stats(dem, transform, {"c": cell}, mask)
    assert stats["c"]["elev_max_m"] == pytest.approx(np.nanmax(dem[:, :10]))


def test_dem_tiles_cover_bounds():
    assert build.dem_tiles((78.8, 29.9, 80.1, 31.1)) == [
        f"N{lat}_00_E0{lon}_00" for lat in (29, 30, 31) for lon in (78, 79, 80)
    ]


# --- Database --------------------------------------------------------------------------------

TEST_REGION = "pytest_mumbai"


@pytest.fixture(scope="module")
def built():
    try:
        with build.engine.connect() as c:
            c.execute(text("SELECT 1"))
    except OperationalError:
        pytest.skip("database not running")
    build.init_db()
    counts = build.build("mumbai", region_id=TEST_REGION, dem=False, layers=["ward"])
    yield counts
    with build.engine.begin() as c:
        c.execute(text("DELETE FROM regions WHERE region_id = :r"), {"r": TEST_REGION})


def _rows(sql: str, **params):
    with build.engine.connect() as c:
        return c.execute(text(sql), {"r": TEST_REGION, **params}).fetchall()


def test_every_ward_has_cells(built):
    rows = _rows(
        "SELECT w.ward_id, count(ca.cell_id) FROM wards w LEFT JOIN cell_admin ca "
        "ON ca.unit_id = w.ward_id AND ca.region_id = :r AND ca.layer = 'ward' "
        "JOIN cells c ON c.cell_id = ca.cell_id AND c.res = 8 GROUP BY 1"
    )
    assert len(rows) == 24 and all(n >= 1 for _, n in rows)


def test_shares_of_inland_cells_sum_to_one(built):
    rows = _rows(
        "SELECT ca.cell_id, sum(ca.share) FROM cell_admin ca JOIN cells c USING (cell_id) "
        "WHERE ca.region_id = :r AND ca.layer = 'ward' AND c.res = 8 AND ST_Within(c.geometry, "
        "(SELECT ST_Union(geometry) FROM wards)) GROUP BY 1"
    )
    assert len(rows) > 300
    assert all(abs(total - 1) < 1e-5 for _, total in rows)  # spherical-area rounding ~1e-6


def test_one_primary_ward_per_cell(built):
    rows = _rows(
        "SELECT cell_id, count(*) FILTER (WHERE is_primary) FROM cell_admin "
        "WHERE region_id = :r AND layer = 'ward' GROUP BY 1"
    )
    assert rows and all(n == 1 for _, n in rows)


def test_ward_area_rebuilt_from_cells(built):
    rows = _rows(
        "SELECT w.ward_id, ST_Area(w.geometry::geography) / 1e6, "
        "sum(ca.share * c.area_km2) FROM wards w JOIN cell_admin ca ON ca.unit_id = w.ward_id "
        "AND ca.region_id = :r AND ca.layer = 'ward' JOIN cells c ON c.cell_id = ca.cell_id "
        "AND c.res = 8 GROUP BY w.ward_id, w.geometry"
    )
    for ward, true_km2, from_cells in rows:
        assert from_cells == pytest.approx(true_km2, rel=0.02), ward


def test_points_well_inside_a_ward_get_it_as_primary(built):
    rows = _rows(
        "SELECT ward_id, ST_X(p), ST_Y(p) FROM (SELECT ward_id, (ST_Dump(ST_GeneratePoints("
        "ST_Buffer(geometry::geography, -1000)::geometry, 10, 26))).geom AS p FROM wards "
        "WHERE ST_Area(ST_Buffer(geometry::geography, -1000)) > 0) s"
    )
    assert len(rows) >= 150
    primary = dict(
        _rows(
            "SELECT cell_id, unit_id FROM cell_admin WHERE region_id = :r AND layer = 'ward' "
            "AND is_primary"
        )
    )
    for ward, lon, lat in rows:
        assert primary[h3.latlng_to_cell(lat, lon, 8)] == ward


def test_res8_parents_are_res7_cells_of_the_pack(built):
    orphans = _rows(
        "SELECT c.cell_id FROM region_cells rc JOIN cells c USING (cell_id) "
        "WHERE rc.region_id = :r AND c.res = 8 AND NOT EXISTS (SELECT 1 FROM region_cells p "
        "WHERE p.region_id = :r AND p.cell_id = c.parent_id)"
    )
    assert orphans == []
    assert built["res8"] > 600 and built["res7"] > 100


def test_migration_runs_once(built):
    from api.db import run_migrations

    with build.engine.begin() as c:
        assert run_migrations(c) == []
    assert (
        _rows("SELECT count(*) FROM schema_migrations WHERE name = '001_regions_cells.sql'")[0][0]
        == 1
    )

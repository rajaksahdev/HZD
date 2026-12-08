"""Stage 34: safe places. Pure checks on small synthetic terrain, building assignment, nearest
places, the official-list reader, and the read-only API routes."""

import ast
import math
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from rasterio.transform import from_origin
from shapely.geometry import Point, Polygon

from models import safe_places as sp
from pipelines.sources import osm_buildings as ob

ROOT = Path(__file__).resolve().parents[1]
ALL = {"flood", "landslide"}


# --- Buildings -----------------------------------------------------------------------------------


def square(lon0: float, lat0: float, metres: float) -> list[tuple[float, float]]:
    d_lat = metres / ob.M_PER_DEG
    d_lon = metres / (ob.M_PER_DEG * math.cos(math.radians(lat0)))
    return [(lon0, lat0), (lon0 + d_lon, lat0), (lon0 + d_lon, lat0 + d_lat),
            (lon0, lat0 + d_lat), (lon0, lat0)]  # fmt: skip


def test_area_and_levels():
    assert ob.area_m2(square(72.8, 19.0, 100.0)) == pytest.approx(10_000, rel=0.01)
    assert ob.levels({}) == 1
    assert ob.levels({"building:levels": "3"}) == 3
    assert ob.levels({"building:levels": "2.5;4"}) == 2
    assert ob.levels({"building:levels": "lots"}) == 1
    assert ob.levels({"building:levels": "200"}) == ob.MAX_LEVELS


def test_assign_sums_buildings_inside_an_outline_and_finds_the_one_under_a_point():
    grounds = Polygon(square(72.8, 19.0, 200.0))
    inside = {"coords": square(72.8005, 19.0005, 30.0), "area_m2": 900.0, "levels": 2}
    outside = {"coords": square(72.81, 19.01, 30.0), "area_m2": 900.0, "levels": 1}
    hall = {"coords": square(72.82, 19.02, 20.0), "area_m2": 400.0, "levels": 1}
    hall_pt = Polygon(hall["coords"]).centroid
    points = {"w1": grounds.representative_point(), "n2": hall_pt, "n3": Point(72.9, 19.1)}
    outlines = {"w1": {"shape": grounds, "building": False, "levels": 1}}
    out = ob.assign(points, outlines, [inside, outside, hall])
    assert out["w1"] == {"floor_m2": 1800.0, "footprint_m2": 900.0, "buildings": 1}
    assert out["n2"]["floor_m2"] == 400.0
    assert "n3" not in out  # nothing found: capacity unknown, not zero


def test_an_outline_tagged_building_counts_itself():
    shape = Polygon(square(72.8, 19.0, 50.0))
    out = ob.assign({"w9": shape.representative_point()},
                    {"w9": {"shape": shape, "building": True, "levels": 3}}, [])  # fmt: skip
    assert out["w9"]["floor_m2"] == pytest.approx(7500, rel=0.01)


def test_near_cells_cover_about_350_m():
    import h3

    cells = ob.near_cells([(19.0, 72.8)])
    assert h3.latlng_to_cell(19.0, 72.8, ob.NEAR_RES) in cells and len(cells) == 7


# --- Checks --------------------------------------------------------------------------------------


GOOD = {"hand_m": 12.0, "slope_deg": 3.0, "steep_uphill": False, "road_m": 40.0,
        "in_lake_corridor": False}  # fmt: skip


def test_a_good_place_is_safe_with_no_reasons():
    assert sp.judge(GOOD, ALL) == {"flood_safe": True, "landslide_safe": True, "reachable": True,
                                   "safe": True, "reasons": []}  # fmt: skip


@pytest.mark.parametrize(
    "change, failed, words",
    [
        ({"hand_m": 2.0}, "flood_safe", "low ground"),
        ({"hand_m": float("nan")}, "flood_safe", "no height above drainage"),
        ({"in_lake_corridor": True}, "flood_safe", "glacial lake"),
        ({"slope_deg": 20.0}, "landslide_safe", "slope of 20"),
        ({"steep_uphill": True}, "landslide_safe", "steep ground"),
        ({"road_m": 400.0}, "reachable", "400 m"),
        ({"road_m": None}, "reachable", "none within 1 km"),
    ],
)
def test_each_failure_has_its_reason(change, failed, words):
    out = sp.judge({**GOOD, **change}, ALL)
    assert out[failed] is False and out["safe"] is False
    assert any(words in r for r in out["reasons"])


def test_only_the_packs_hazards_are_checked():
    low_steep = {**GOOD, "hand_m": 1.0, "slope_deg": 30.0}
    assert sp.judge(low_steep, {"landslide"})["flood_safe"] is True
    assert sp.judge(low_steep, {"flood"})["landslide_safe"] is True
    assert sp.judge({**GOOD, "in_lake_corridor": True}, {"glof"})["flood_safe"] is False
    assert sp.judge(low_steep, set())["safe"] is True  # no hazard: only the road counts


def test_limits_are_the_agreed_ones():
    assert (sp.HAND_MIN_M, sp.SLOPE_MAX_DEG, sp.STEEP_DEG, sp.UPHILL_M, sp.ROAD_M) == (
        5.0, 15.0, 25.0, 200.0, 250.0)  # fmt: skip
    assert sp.M2_PER_PERSON == 3.5
    assert "hospital" not in sp.SHELTER_CATEGORIES


def test_capacity_is_floor_over_sphere_space():
    assert sp.capacity(35.0) == 10 and sp.capacity(34.9) == 9
    assert sp.capacity(None) is None and sp.capacity(0.0) is None
    assert sp.capacity(float("nan")) is None


def terrain(n: int = 41, px_deg: float = 30 / 111_320):
    """Flat ground at 100 m on a grid of about 30 m pixels around (19, 73)."""
    tr = from_origin(73.0 - n // 2 * px_deg, 19.0 + n // 2 * px_deg, px_deg, px_deg)
    return np.full((n, n), 100.0), np.zeros((n, n)), tr


def test_steep_ground_counts_only_above_the_place_and_near_it():
    dem, slope, tr = terrain()
    c = dem.shape[0] // 2
    assert sp.steep_uphill(dem, slope, tr, 19.0, 73.0) is False
    dem2, slope2 = dem.copy(), slope.copy()
    dem2[c - 3, c], slope2[c - 3, c] = 150.0, 35.0  # about 90 m away, higher and steep
    assert sp.steep_uphill(dem2, slope2, tr, 19.0, 73.0) is True
    dem3, slope3 = dem.copy(), slope.copy()
    dem3[c - 3, c], slope3[c - 3, c] = 50.0, 35.0  # steep but below the place
    assert sp.steep_uphill(dem3, slope3, tr, 19.0, 73.0) is False
    dem4, slope4 = dem.copy(), slope.copy()
    dem4[c - 12, c], slope4[c - 12, c] = 150.0, 35.0  # about 360 m away
    assert sp.steep_uphill(dem4, slope4, tr, 19.0, 73.0) is False
    assert sp.steep_uphill(dem, slope, tr, 25.0, 73.0) is None  # outside the terrain


def test_value_at_outside_the_raster_is_nan():
    dem, _, tr = terrain()
    assert sp.value_at(dem, tr, 19.0, 73.0) == 100.0
    assert math.isnan(sp.value_at(dem, tr, 30.0, 73.0))


# --- Nearest places -------------------------------------------------------------------------------


def test_nearest_ranks_places_by_great_circle_distance():
    cells = pd.DataFrame({"cell_id": ["a"], "lat": [19.0], "lon": [73.0]})
    places = pd.DataFrame({"place_id": ["far", "near", "mid"], "lat": [19.02, 19.001, 19.01],
                           "lon": [73.0, 73.0, 73.0]})  # fmt: skip
    out = sp.nearest(cells, places, 2)
    assert list(out["place_id"]) == ["near", "mid"] and list(out["rank"]) == [1, 2]
    assert out["km"].iloc[0] == pytest.approx(0.111, abs=0.002)
    assert sp.nearest(cells, places.iloc[:0], 3).empty


def test_everyone_is_counted_at_their_nearest_place():
    near = pd.DataFrame({"cell_id": ["a", "a", "b"], "rank": [1, 2, 1],
                         "place_id": ["p", "q", "p"], "km": [1, 2, 1]})  # fmt: skip
    assert sp.load_on_nearest(near, {"a": 100.0, "b": 50.0}) == {"p": 150.0}


def test_official_list_reader(tmp_path):
    (tmp_path / "mumbai.csv").write_text(
        "name,lat,lon,capacity\nWard school,19.01,72.84,250\nHall,19.02,72.85,\n", encoding="utf-8"
    )
    rows = sp.read_official("mumbai", tmp_path)
    assert [r["place_id"] for r in rows] == ["official:1", "official:2"]
    assert rows[0]["capacity_given"] == 250 and rows[1]["capacity_given"] is None
    assert all(r["source"] == "official" and r["category"] == "shelter" for r in rows)
    assert sp.read_official("sikkim", tmp_path) == []


# --- Rules and the API ---------------------------------------------------------------------------


def test_safe_places_feeds_no_alert_and_reads_no_replay():
    for rel in ("models/safe_places.py", "pipelines/sources/osm_buildings.py",
                "api/safe_places_view.py"):  # fmt: skip
        tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
        mods = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        mods |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        assert not [m for m in mods if m.split(".")[0] in ("alerts", "replay", "evaluation")]


def test_the_api_routes_are_read_only():
    from api import safe_places_view

    methods = {m for r in safe_places_view.router.routes for m in r.methods}
    assert methods == {"GET"}


def test_routes_answer_for_a_built_pack_and_refuse_unknown_ones():
    from fastapi.testclient import TestClient
    from sqlalchemy import text

    from api.db import engine
    from api.main import app

    client = TestClient(app)
    assert client.get("/v1/regions/nowhere/safe-places").status_code == 404
    with engine.connect() as conn:
        n = conn.execute(text("SELECT count(*) FROM safe_places WHERE region_id = 'mumbai'"))
        if n.scalar() == 0:
            pytest.skip("safe places not built: python -m models.safe_places --pack mumbai")
    body = client.get("/v1/regions/mumbai/safe-places", params={"safe": True}).json()
    assert body["count"] > 0 and all(p["safe"] and p["reasons"] == [] for p in body["places"])
    assert "Not an official shelter list" in body["note"]
    unsafe = client.get("/v1/regions/mumbai/safe-places", params={"safe": False}).json()
    assert all(p["reasons"] for p in unsafe["places"])
    gaps = client.get("/v1/regions/mumbai/safe-places/gaps").json()
    assert all(
        g["km_to_safe_shelter"] is None or g["km_to_safe_shelter"] >= 2 for g in gaps["gaps"]
    )
    cell = gaps["gaps"][0]["cell_id"] if gaps["gaps"] else None
    if cell:
        near = client.get(f"/v1/regions/mumbai/cells/{cell}/safe-places").json()
        kms = [s["km"] for s in near["shelters"]]
        assert kms == sorted(kms) and all(s["shelter"] and s["safe"] for s in near["shelters"])
    assert client.get("/v1/regions/mumbai/cells/nope/safe-places").status_code == 404


# --- Least exposed (fallback) tier --------------------------------------------------------------


def test_uphill_max_is_the_steepest_higher_ground_nearby():
    dem, slope, tr = terrain()
    c = dem.shape[0] // 2
    assert sp.uphill_max(dem, slope, tr, 19.0, 73.0) == 0.0
    dem[c - 2, c], slope[c - 2, c] = 120.0, 31.0
    dem[c + 2, c], slope[c + 2, c] = 80.0, 45.0  # steeper, but below: not counted
    assert sp.uphill_max(dem, slope, tr, 19.0, 73.0) == 31.0
    assert sp.uphill_max(dem, slope, tr, 25.0, 73.0) is None


def test_exposure_under_one_passes_both_landslide_checks():
    assert sp.exposure(7.5, 12.5) == pytest.approx(0.5)
    assert sp.exposure(30.0, 10.0) == pytest.approx(2.0)
    assert sp.exposure(3.0, 50.0) == pytest.approx(2.0)
    assert math.isnan(sp.exposure(None, 10.0))
    for slope, up in [(14.9, 24.9), (15.0, 0.0), (0.0, 25.0)]:
        judged = sp.judge({**GOOD, "slope_deg": slope, "steep_uphill": up >= sp.STEEP_DEG},
                          {"landslide"})["landslide_safe"]  # fmt: skip
        assert judged == (sp.exposure(slope, up) < 1)


def test_fallback_picks_the_least_exposed_of_the_nearest():
    cells = pd.DataFrame({"cell_id": ["a"], "lat": [27.33], "lon": [88.61]})
    pool = pd.DataFrame({"place_id": ["near_steep", "mid_gentle", "far_gentlest"],
                         "lat": [27.331, 27.34, 28.5], "lon": [88.61, 88.61, 88.61],
                         "exposure": [2.5, 1.2, 1.01]})  # fmt: skip
    out = sp.fallback(cells, pool, k=2)
    # all three are within the pool of 10 nearest: ranked by exposure, not distance
    assert list(out["place_id"]) == ["far_gentlest", "mid_gentle"]
    assert list(out["rank"]) == [1, 2]
    assert sp.fallback(cells, pool.iloc[:0]).empty


def test_fallback_is_labelled_not_safe_in_the_api():
    from api import safe_places_view

    assert "NOT the landslide rule" in safe_places_view.LEAST_NOTE
    assert "Not safe by the rule" in safe_places_view.LEAST_NOTE

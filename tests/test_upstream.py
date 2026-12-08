"""Stage 32b: upstream countdown (models/upstream.py, evaluation/upstream.py)."""

import ast
import math
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import h3
import numpy as np
import pytest
from rasterio.transform import Affine
from shapely.geometry import box

import regions
from evaluation import upstream as ev
from models import upstream as up

ROOT = Path(__file__).resolve().parents[1]
RES = 1 / 3600  # 1 arc-second, as the Copernicus 30 m terrain
T0 = Affine(RES, 0, 88.0, 0, -RES, 27.9)  # north-west corner of a small Sikkim window
E, SE, S, PIT = 1, 2, 4, -1


def east_river(shape=(41, 200), row=20) -> dict:
    """Terrain: a river running east along `row`, valley sides draining onto it, rising
    1 m per pixel away from it; the river drops 0.5 m per pixel eastwards."""
    h, w = shape
    fdir = np.where(np.arange(h)[:, None] < row, S, -S).repeat(w, axis=1).astype("int16")
    fdir[fdir == -S] = 64  # below the river: drain north
    fdir[row, :] = E
    dem = np.abs(np.arange(h)[:, None] - row).astype("float64") * 1.0 + 0 * np.arange(w)
    dem = dem + (w - np.arange(w))[None, :] * 0.5
    acc = np.ones(shape)
    acc[row, :] = np.arange(1, w + 1) * h
    return {"flowdir": fdir, "flowacc": acc, "dem_filled": dem, "transform": T0}


# --- Path and distance ------------------------------------------------------------------------


def test_trace_follows_the_d8_codes_to_the_edge():
    t = east_river()
    rows, cols = up.trace(t["flowdir"], (5, 3))
    assert list(rows[:16]) == list(range(5, 21))  # south to the river
    assert set(rows[15:]) == {20} and cols[-1] == t["flowdir"].shape[1] - 1  # then east


def test_trace_stops_at_a_pit_and_never_loops():
    fdir = np.full((3, 3), E, dtype="int16")
    fdir[1, 2] = PIT
    rows, cols = up.trace(fdir, (1, 0))
    assert list(zip(rows, cols, strict=True)) == [(1, 0), (1, 1), (1, 2)]
    loop = np.array([[E, S], [64, 16]], dtype="int16")  # a 2x2 cycle
    rows, _ = up.trace(loop, (0, 0))
    assert len(rows) == 4


def test_distance_along_the_path_counts_diagonals_and_latitude():
    rows, cols = np.array([0, 0, 1]), np.array([0, 1, 2])
    d = up.along(rows, cols, T0)
    dx, dy = RES * up.M_PER_DEG * math.cos(math.radians(27.9)), RES * up.M_PER_DEG
    assert d[0] == 0
    assert d[1] == pytest.approx(dx, rel=1e-3)
    assert d[2] - d[1] == pytest.approx(math.hypot(dx, dy), rel=1e-3)


def test_arrival_is_distance_over_speed_and_fast_never_after_slow():
    km = np.array([0.0, 36_000.0, 72_000.0])
    fast, slow = up.hours(km, up.FAST_MS), up.hours(km, up.SLOW_MS)
    assert list(fast) == [0.0, 1.0, 2.0]  # 10 m/s: 36 km an hour
    assert np.all(fast <= slow)


def test_the_speed_range_is_fixed_in_the_code():
    assert (up.FAST_MS, up.SLOW_MS) == (10.0, 2.5)
    tree = ast.parse((ROOT / "models" / "upstream.py").read_text(encoding="utf-8"))
    imported = {
        (n.module or "").split(".")[0] if isinstance(n, ast.ImportFrom) else a.name.split(".")[0]
        for n in ast.walk(tree)
        if isinstance(n, ast.Import | ast.ImportFrom)
        for a in n.names
    }
    assert not imported & {"evaluation", "alerts", "delivery", "console"}
    assert "labels" not in (ROOT / "models" / "upstream.py").read_text(encoding="utf-8")


# --- Start points -----------------------------------------------------------------------------


def test_a_start_point_snaps_to_the_river():
    t = east_river()
    assert up.snap(t["flowacc"], (17, 50), 5) == (20, 55)  # most drainage within 5 px
    assert up.snap(t["flowacc"], (20, 50), 5) == (20, 50)  # already on the river: stays


def test_a_lake_drains_from_its_outlet():
    t = east_river()
    lon0, lat0 = T0.c, T0.f
    lake = box(lon0 + 10 * RES, lat0 - 22 * RES, lon0 + 30 * RES, lat0 - 18 * RES)
    r, c = up.lake_outlet(lake, t)
    assert r == 20 and 30 <= c <= 33  # the lake's (or next) river pixel draining most


# --- Corridor ---------------------------------------------------------------------------------


def test_the_corridor_keeps_low_ground_near_the_river_only():
    t = east_river(shape=(121, 120), row=60)
    rows, cols = up.trace(t["flowdir"], (60, 0))
    dist = up.along(rows, cols, T0)
    cor = up.corridor(rows, cols, dist, t["dem_filled"], T0)
    off = np.abs(cor["rows"] - 60)
    assert off.max() == up.RISE_MAX_M  # 1 m per pixel: 20 px up the side, no more
    assert np.all(cor["rise_m"] <= up.RISE_MAX_M)
    i = np.flatnonzero((cor["rows"] == 50) & (cor["cols"] == 40))[0]
    assert cor["along_m"][i] == pytest.approx(dist[40])  # takes its nearest river pixel's time


def test_the_corridor_is_never_wider_than_lateral_m(monkeypatch):
    monkeypatch.setattr(up, "RISE_MAX_M", 1e9)
    t = east_river(shape=(201, 60), row=100)
    rows, cols = up.trace(t["flowdir"], (100, 0))
    cor = up.corridor(rows, cols, up.along(rows, cols, T0), t["dem_filled"], T0)
    dy = RES * up.M_PER_DEG
    assert np.abs(cor["rows"] - 100).max() * dy <= up.LATERAL_M


def test_cells_take_their_earliest_arrival():
    cor = {"rows": np.array([5, 5, 5]), "cols": np.array([1, 2, 3]),
           "along_m": np.array([3600.0, 36_000.0, 7200.0]), "rise_m": np.zeros(3)}  # fmt: skip
    table = up.cell_table(cor, T0)
    assert len(table) == 1
    assert table[0]["km"] == 3.6 and table[0]["fast_h"] == 0.1 and table[0]["pixels"] == 3


def test_the_countdown_is_marked_test_and_ordered_downstream():
    t = east_river(shape=(61, 400), row=30)
    lat, lon = up.to_latlon(T0, 30, 50)  # on the river: not moved
    r = up.countdown("sikkim", lat, lon, terrain=t, people={})
    assert r["test"] is True and r["speeds_ms"] == [10.0, 2.5]
    kms = [c["km"] for c in r["cells"]]
    assert kms == sorted(kms) and kms[0] == 0
    assert all(c["fast_h"] <= c["slow_h"] for c in r["cells"])
    assert r["path_km"] == pytest.approx(349 * RES * up.M_PER_DEG * math.cos(math.radians(27.9))
                                         / 1000, abs=0.2)  # fmt: skip
    assert 5.5 < up.arrival_at(r, *up.to_latlon(T0, 30, 300))["km"] <= 6.8  # 250 px, earliest pixel


def test_a_point_outside_the_terrain_is_refused():
    with pytest.raises(ValueError):
        up.countdown("sikkim", 10.0, 70.0, terrain=east_river(), people={})


# --- The replayed events ----------------------------------------------------------------------


def test_every_event_has_a_sourced_start_in_its_pack():
    starts = ev.read_starts()
    assert set(starts) == set(ev.TITLES)
    for name, e in starts.items():
        s = e["start"]
        assert s is not None and s["source_url"].startswith("https://") and s["quote"], name
        b = regions.load(s["pack"]).bbox
        assert b[0] <= float(s["lon"]) <= b[2] and b[1] <= float(s["lat"]) <= b[3], name
        for c in e["checks"]:
            assert c["time_local"] and c["source_url"].startswith("https://")


def test_local_times_use_nepal_time_in_nepal():
    t = ev.local_time("nepal_bagmati", "2025-07-08", "03:15")
    assert t.utcoffset() == timedelta(hours=5, minutes=45)
    assert ev.local_time("sikkim", "2023-10-03", "22:13").utcoffset() == timedelta(hours=5.5)
    assert ev.local_time("sikkim", "2023-10-03", "") is None


def fake_result(cells: list[tuple[str, float]]) -> dict:
    rows = [{"cell_id": c, "km": km, "fast_h": km / 36, "slow_h": km / 9} for c, km in cells]
    return {"pack": "sikkim", "cells": rows}


def test_a_reported_time_is_checked_against_the_window():
    lat, lon = 27.6045, 88.6456
    cell = h3.latlng_to_cell(lat, lon, 8)
    r = fake_result([(cell, 72.0)])  # 2 h fast, 8 h slow
    at = datetime(2023, 10, 3, 22, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
    row = {"place": "x", "day": "2023-10-04", "lat": str(lat), "lon": str(lon)}
    inside = ev.check_timing(r, at, {**row, "time_local": "01:00"})
    assert inside["inside"] is True and inside["implied_ms"] == pytest.approx(6.7, abs=0.1)
    early = ev.check_timing(r, at, {**row, "time_local": "23:00", "day": "2023-10-03"})
    assert early["inside"] is False


def test_a_coarse_point_counts_only_within_its_own_accuracy():
    cell = h3.latlng_to_cell(27.6, 88.6, 8)
    r = fake_result([(cell, 10.0)])
    far = (27.6 + 3 / 111.32, 88.6)  # about 3 km north
    assert ev.score_point(r, *far, 1000)["in_corridor"] is False
    assert ev.score_point(r, *far, 5000)["in_corridor"] is True
    assert ev.score_point(r, 27.6, 88.6, 0)["km_along"] == 10.0


@pytest.mark.parametrize("pack", up.HILL_PACKS)
def test_saved_lake_lists_stay_inside_their_pack(pack):
    from pipelines.sources import himag

    if not himag.out_path(pack).exists():
        pytest.skip(f"no lake list here: python -m pipelines.ingest --region {pack} --source himag")
    lakes = himag.load(pack)
    b = regions.load(pack).bbox
    p = lakes.geometry.representative_point()
    assert len(lakes) and lakes["gl_id"].is_unique
    assert ((p.x >= b[0]) & (p.x <= b[2]) & (p.y >= b[1]) & (p.y <= b[3])).all()

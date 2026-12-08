"""Stage 35: hazard-aware walking routes and signed route packs. Small hand-made networks for the
routing, real Ed25519 keys (made in a temporary folder) for the packs, and the read-only API."""

import ast
import base64
import math
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import shapely
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from rasterio.transform import from_origin

from alerts import keys, pack_keys
from models import route_pack as rp
from models import routing as rt
from models import safe_places as sp

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
D = 0.001  # about 111 m of latitude


# --- Pure pieces ---------------------------------------------------------------------------------


def test_tobler_walking_speed():
    assert rt.tobler_kmh(0.0) == pytest.approx(5.04, abs=0.01)
    assert rt.tobler_kmh(-0.05) == pytest.approx(6.0)  # gentle descent is fastest
    assert rt.tobler_kmh(0.2) < rt.tobler_kmh(0.0) and rt.tobler_kmh(-0.3) < rt.tobler_kmh(0.0)


def test_profiles_follow_the_packs_hazards():
    assert rt.profiles_for(["flood", "heat", "landslide"]) == ["none", "flood", "landslide"]
    assert rt.profiles_for(["glof"]) == ["none", "flood"]
    assert rt.profiles_for(["landslide"]) == ["none", "landslide"]


def test_agreed_limits():
    assert (rt.FLOOD_HAND_M, rt.STEEP_DEG, rt.ABOVE_M) == (3.0, 25.0, 100.0)
    assert rp.EXPIRY_DAYS == 30
    assert rt.LEAST_EXPOSED_MIN == 60.0 and rt.PENALTY >= 1000


def test_steep_above_matches_the_per_place_check():
    n, px = 31, 30 / 111_320
    tr = from_origin(73.0 - n // 2 * px, 19.0 + n // 2 * px, px, px)
    rng = np.random.default_rng(3)
    dem = rng.uniform(0, 100, (n, n))
    slope = rng.uniform(0, 40, (n, n))
    grid = rt.steep_above(dem, slope, tr, radius_m=100.0)
    for r, c in [(15, 15), (10, 20), (5, 5), (25, 12)]:
        lat = tr.f + (r + 0.5) * tr.e
        lon = tr.c + (c + 0.5) * tr.a
        assert grid[r, c] == sp.steep_uphill(dem, slope, tr, lat, lon, radius_m=100.0)


def test_sample_fills_outside_the_raster():
    tr = from_origin(73.0, 19.0, 0.01, 0.01)
    a = np.arange(4.0).reshape(2, 2)
    out = rt.sample(a, tr, [18.995, 18.985, 25.0], [73.005, 73.015, 73.0])
    assert out[0] == 0.0 and out[1] == 3.0 and math.isnan(out[2])


def test_accumulate_sums_along_the_tree():
    pred = np.array([-9999, 0, 1, 2, 0, -9999, -9999])
    w = np.array([0, 1, 2, 3, 10, 0, 5.0])
    assert rt.accumulate(pred, w).tolist() == [0, 1, 3, 6, 10, 0, 0]


# --- Routing on a hand-made network --------------------------------------------------------------


class FakeFlags:
    """Flags pieces whose midpoint lies inside `box` (lat0, lat1, lon0, lon1) for `profile`;
    heights rise with latitude by `rise` metres per degree."""

    def __init__(self, box=None, profile="flood", rise=0.0):
        self.box, self.profile, self.rise = box, profile, rise

    def elevation(self, lat, lon):
        return np.asarray(lat) * self.rise

    def __call__(self, lat, lon):
        lat, lon = np.asarray(lat), np.asarray(lon)
        if self.box is None:
            return {self.profile: np.zeros(len(lat), bool)}
        a, b, c, d = self.box
        return {self.profile: (lat > a) & (lat < b) & (lon > c) & (lon < d)}


def ladder():
    """A straight road from (0, 0) north to (4D, 0), and a detour east around its middle. As in
    OSM, the roads meet at shared vertices (D and 3D)."""
    return [
        shapely.LineString([(0, 0), (0, D), (0, 3 * D), (0, 4 * D)]),
        shapely.LineString([(0, D), (2 * D, D), (2 * D, 3 * D), (0, 3 * D)]),
    ]


@pytest.fixture
def small(monkeypatch):
    monkeypatch.setattr(rt, "MIN_COMPONENT", 1)


def run(net, profile):
    snap = rt.Snapper(net)
    origins = pd.DataFrame({"cell_id": ["c"], "lat": [0.0], "lon": [0.0]})
    origins["node"], origins["snap_m"] = snap(origins["lat"].to_numpy(), origins["lon"].to_numpy())
    places = pd.DataFrame({"place_id": ["p"], "lat": [4 * D], "lon": [0.0]})
    rows, _ = rt.route_to(net, snap, profile, places, origins, "shelter")
    assert len(rows) == 1
    return rows[0]


def test_a_route_goes_round_a_flagged_road_when_it_can(small):
    middle = (1.2 * D, 2.8 * D, -0.5 * D, 0.5 * D)  # the direct road between the rungs
    net = rt.network(ladder(), FakeFlags(middle))
    direct = run(net, "none")
    detour = run(net, "flood")
    assert direct["flagged_m"] == 0 and direct["road_km"] == pytest.approx(0.445, abs=0.01)
    assert detour["flagged_m"] == 0
    assert detour["road_km"] == pytest.approx(0.445 + 4 * 0.111, abs=0.02)
    assert detour["walk_min"] > direct["walk_min"]


def test_with_no_other_way_the_route_crosses_and_says_how_far(small):
    whole = (-1.0, 1.0, -1.0, 1.0)
    net = rt.network([shapely.LineString([(0, 0), (0, 4 * D)])], FakeFlags(whole))
    row = run(net, "flood")
    assert (
        row["flagged_m"] == pytest.approx(row["road_km"] * 1000, rel=0.01)
        and row["flagged_m"] > 400
    )


def test_walking_uphill_takes_longer(small):
    flat = run(rt.network(ladder(), FakeFlags()), "none")
    climb = run(rt.network(ladder(), FakeFlags(rise=100 / (4 * D))), "none")  # 100 m up
    assert climb["road_km"] == pytest.approx(flat["road_km"])
    assert climb["walk_min"] > flat["walk_min"] * 1.5


def test_a_short_piece_across_a_pixel_edge_is_not_a_cliff(small):
    # 2 m of road whose ends read 10 m apart on the DEM: the grade is taken over one 30 m pixel
    two_m = 2 / 111_320
    net = rt.network([shapely.LineString([(0, 0), (0, two_m)])], FakeFlags(rise=10 / two_m))
    mins = float(net.minutes(net.u, net.v)[0])
    assert mins == pytest.approx(2 / 1000 / rt.tobler_kmh(10 / rt.MIN_RUN_M) * 60, rel=0.01)
    assert mins < 0.1  # not hours, as a 2 m run would give


def test_route_line_starts_at_the_cell_and_ends_at_the_place(small):
    row = run(rt.network(ladder(), FakeFlags()), "none")
    coords = shapely.get_coordinates(shapely.from_wkb(row["wkb"]))
    assert tuple(coords[0]) == (0.0, 0.0) and tuple(coords[-1]) == pytest.approx((0.0, 4 * D))


def test_long_straight_roads_are_split_into_short_pieces(small):
    net = rt.network([shapely.LineString([(0, 0), (0, 10 * D)])], FakeFlags())
    assert net.length_m.max() <= rt.SEG_M + 1e-6 and len(net.u) == 23


def test_routes_that_meet_are_stored_once_and_rebuild_exactly():
    # a zigzag road north (no vertex on a straight line, so none is simplified away)
    xy = {n: ((n % 2) * D / 2, n * D) for n in range(10)}
    xy.update({20: (D, 2.5 * D), 21: (2 * D, 2 * D)})  # a side road joining at node 2
    tree = rt.Tree(tol=0.0)
    first = tree.add((0.0, -D), list(range(10)), xy.__getitem__, (0.0, 10 * D))
    second = tree.add((3 * D, 2 * D), [21, 20, 2, 3, 4, 5, 6, 7, 8, 9], xy.__getitem__, None)
    assert tree.frags[second][1] == (first, 3)  # joins the first route at its vertex for node 2
    assert len(tree.frags[second][0]) == 4  # start, 21, 20, 2: not the shared stretch
    whole = [(3 * D, 2 * D)] + [xy[n] for n in (21, 20, 2, 3, 4, 5, 6, 7, 8, 9)]  # node 2 once
    assert tree.line(second) == whole + [(0.0, 10 * D)]
    assert tree.line(first) == [(0.0, -D)] + [xy[n] for n in range(10)] + [(0.0, 10 * D)]


def test_simplified_fragments_still_join_on_a_kept_vertex():
    xy = {n: (0.0, n * D) for n in range(10)}  # straight: simplifying keeps only the ends
    xy[20] = (D, 5 * D)
    tree = rt.Tree(tol=0.0001)
    first = tree.add((0.0, -D), list(range(10)), xy.__getitem__, (0.0, 10 * D))
    second = tree.add((2 * D, 5 * D), [20, 5, 6, 7, 8, 9], xy.__getitem__, None)
    j, p = tree.frags[second][1]
    assert j == first and tree.frags[first][0][p] == (0.0, 10 * D)
    assert tree.line(second)[-1] == (0.0, 10 * D)


# --- Polylines and packs -------------------------------------------------------------------------


def test_polyline_matches_googles_example_and_round_trips():
    pts = [(38.5, -120.2), (40.7, -120.95), (43.252, -126.453)]
    assert rp.encode(pts) == "_p~iF~ps|U_ulLnnqC_mqNvxq`@"
    assert rp.decode(rp.encode(pts)) == pts


def routes_and_places():
    """Cell a's two profiles start at their own fragments that join one shared stretch; cell
    b's least exposed route is one fragment. One unused fragment must be left out."""
    routes = [
        {"cell_id": "a", "profile": "none", "kind": "shelter", "place_id": "osm:w1",
         "road_km": 0.2, "walk_min": 2.4, "flagged_m": 0.0, "frag": 1},
        {"cell_id": "c", "profile": "none", "kind": "shelter", "place_id": "osm:w1",
         "road_km": 0.3, "walk_min": 3.6, "flagged_m": 0.0, "frag": 0},
        {"cell_id": "b", "profile": "none", "kind": "least_exposed", "place_id": "osm:n2",
         "road_km": 3.0, "walk_min": 41.0, "flagged_m": 120.0, "frag": 0},
    ]  # fmt: skip
    fragments = {
        ("none", "shelter", 0): {"line": [(19.0, 72.8), (19.001, 72.801), (19.002, 72.8)],
                                 "next": None},
        ("none", "shelter", 1): {"line": [(18.99, 72.79), (19.001, 72.801)], "next": (0, 1)},
        ("none", "shelter", 2): {"line": [(18.0, 72.0), (19.0, 72.8)], "next": (0, 0)},
        ("none", "least_exposed", 0): {"line": [(19.1, 72.9), (19.0, 72.8)], "next": None},
    }  # fmt: skip
    places = [
        {"place_id": "osm:w1", "name": "School", "category": "school", "lat": 19.001,
         "lon": 72.801, "capacity": 300, "safe": True},
        {"place_id": "osm:n2", "name": None, "category": "community_hall", "lat": 19.0,
         "lon": 72.8, "capacity": None, "safe": False},
        {"place_id": "osm:n3", "name": "Unused", "category": "school", "lat": 19.2,
         "lon": 72.7, "capacity": 10, "safe": True},
    ]  # fmt: skip
    return routes, fragments, places


def test_pack_body_shares_lines_and_lists_only_used_places():
    routes, fragments, places = routes_and_places()
    body = rp.body_for("mumbai", ["none", "flood"], routes, fragments, places, 4, NOW)
    assert body["format"] == rp.FORMAT and body["sequence"] == 4
    assert body["expires_at"] == (NOW + timedelta(days=30)).isoformat(timespec="seconds")
    assert len(body["lines"]) == 3  # fragments 0 and 1 and the least exposed; 2 is unused
    a = body["cells"]["a"]["none"][0][5]
    assert rp.unroll(body, a) == [(18.99, 72.79), (19.001, 72.801), (19.002, 72.8)]
    c = body["cells"]["c"]["none"][0][5]
    assert rp.unroll(body, c) == [(19.0, 72.8), (19.001, 72.801), (19.002, 72.8)]
    assert [p[0] for p in body["places"]] == ["osm:n2", "osm:w1"]
    assert body["cells"]["b"]["none"][0][0] == "least_exposed"
    assert body["places"][0][6] is False  # least exposed: never marked safe
    assert "not safe by the rule" in body["note"]


@pytest.fixture
def keyfiles(tmp_path, monkeypatch):
    monkeypatch.setenv("ALERT_SIGNING_KEY_PATH", str(tmp_path / "alert_key.pem"))
    monkeypatch.setenv("PACK_SIGNING_KEY_PATH", str(tmp_path / "pack_key.pem"))
    alert = keys.generate()
    pack = pack_keys.generate()
    return alert, pack


def trusted_of(private, kid_fn=pack_keys.key_id):
    raw = keys.public_raw(private)
    return {kid_fn(raw): base64.b64encode(raw).decode()}


def signed_pack(private, sequence=2):
    return rp.sign(rp.body_for("mumbai", ["none"], *routes_and_places(), sequence, NOW), private)


def test_a_pack_round_trips_and_every_bad_pack_is_refused(keyfiles):
    _, pack_key = keyfiles
    trusted = trusted_of(pack_key)
    good = signed_pack(pack_key)
    assert good["key_id"].startswith("hzp-")
    assert rp.check(good, trusted, NOW, last_sequence=1) == (True, "accepted")
    assert rp.check({**good, "region": "sikkim"}, trusted, NOW) == (False, "bad signature")
    bad_cells = {**good, "cells": {**good["cells"], "x": {}}}
    assert rp.check(bad_cells, trusted, NOW) == (False, "bad signature")
    assert rp.check(good, trusted, NOW + timedelta(days=31)) == (False, "expired")
    assert rp.check(good, trusted, NOW, last_sequence=2) == (False, "repeat")
    assert rp.check(good, trusted, NOW, last_sequence=3) == (False, "old")
    assert rp.check({**good, "format": "x"}, trusted, NOW) == (False, "not a route pack")
    stranger = Ed25519PrivateKey.generate()
    assert rp.check(signed_pack(stranger), trusted, NOW) == (False, "unknown key")


def test_a_pack_signed_with_the_alert_key_is_refused(keyfiles):
    alert_key, pack_key = keyfiles
    body = rp.body_for("mumbai", ["none"], *routes_and_places(), 2, NOW)
    as_alert = {**body, "key_id": keys.key_id(keys.public_raw(alert_key))}
    as_alert["signature"] = keys.sign(alert_key, as_alert)
    # a phone ships the pack key; even if the alert key were listed too, its hzd- id is refused
    both = {**trusted_of(pack_key), **trusted_of(alert_key, keys.key_id)}
    assert rp.check(as_alert, trusted_of(pack_key), NOW) == (False, "unknown key")
    assert rp.check(as_alert, both, NOW) == (False, "unknown key")


def test_an_alert_signed_with_the_pack_key_is_refused(keyfiles):
    from relay import attack
    from relay.device import Packet, Phone

    alert_key, pack_key = keyfiles
    kid = pack_keys.key_id(keys.public_raw(pack_key))
    msg = attack.signed(
        pack_key,
        alert_id="flood-K-W-x",
        key_id=kid,
        hazard="flood",
        ward_id="K-W",
        issued_at=attack.START,
        expires_at=attack.START + timedelta(hours=12),
        trust="high",
        is_test=True,
        sequence=1,
        severity="orange",
        action_code="FLOOD_AVOID_LOW_ROADS",
    )
    trusted_alerts = trusted_of(alert_key, keys.key_id)
    now = attack.START + timedelta(minutes=5)
    assert Phone(1).check(Packet(msg, 0), trusted_alerts, now) == (False, "unknown key")


def test_the_pack_key_is_never_the_alert_key(tmp_path, monkeypatch, keyfiles):
    alert_path = tmp_path / "alert_key.pem"
    with pytest.raises(ValueError):
        pack_keys.generate(alert_path)
    with pytest.raises(ValueError):
        pack_keys.load(alert_path)
    copy = tmp_path / "copy.pem"
    copy.write_bytes(alert_path.read_bytes())
    with pytest.raises(ValueError, match="alert key"):
        pack_keys.load(copy)
    with pytest.raises(FileExistsError):
        pack_keys.generate()  # refuses to overwrite
    assert pack_keys.load().private_bytes_raw() != keys.load().private_bytes_raw()


def test_the_same_pack_gives_the_same_bytes(tmp_path, keyfiles):
    _, pack_key = keyfiles
    pack = signed_pack(pack_key)
    sha1, n1 = rp.write(pack, tmp_path / "a.json.gz")
    sha2, n2 = rp.write(pack, tmp_path / "b.json.gz")
    assert (sha1, n1) == (sha2, n2) and rp.read(tmp_path / "a.json.gz") == pack


# --- Rules and the API ---------------------------------------------------------------------------


def _imports(rel: str) -> set[str]:
    tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
    mods = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    mods |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom) and n.module == "alerts":
            mods |= {f"alerts.{a.name}" for a in n.names}
    return mods


def test_the_api_never_opens_a_private_key_and_routes_reach_no_alert():
    api_mods = _imports("api/routes_view.py")
    assert not [m for m in api_mods if m.startswith("alerts")]
    for rel in ("models/routing.py", "models/route_pack.py"):
        mods = _imports(rel)
        assert not [m for m in mods if m.split(".")[0] in ("replay", "evaluation")]
        assert "alerts.engine" not in mods and "alerts.operators" not in mods


def test_the_migration_keeps_pack_keys_apart():
    sql = (ROOT / "api/migrations/007_routes.sql").read_text(encoding="utf-8")
    assert "CREATE TABLE IF NOT EXISTS pack_keys" in sql and "hzp-" in sql
    assert "alert_keys" not in sql.split("CREATE TABLE")[1]


def test_the_routes_api_is_read_only():
    from api import routes_view

    assert {m for r in routes_view.router.routes for m in r.methods} == {"GET"}


def test_routes_and_pack_are_served_for_a_built_pack():
    import gzip
    import json

    from fastapi.testclient import TestClient
    from sqlalchemy import text

    from api.db import engine
    from api.main import app

    client = TestClient(app)
    assert client.get("/v1/regions/nowhere/route-pack").status_code == 404
    with engine.connect() as conn:
        n = conn.execute(text("SELECT count(*) FROM route_packs WHERE region_id = 'mumbai'"))
        if n.scalar() == 0:
            pytest.skip("no Mumbai route pack: python -m models.routing / models.route_pack")
    info = client.get("/v1/regions/mumbai/route-pack/info").json()
    got = client.get("/v1/regions/mumbai/route-pack")
    assert got.status_code == 200 and int(got.headers["x-pack-sequence"]) == info["sequence"]
    import hashlib

    assert hashlib.sha256(got.content).hexdigest() == info["sha256"]
    pack = json.loads(gzip.decompress(got.content))
    trusted = {k["key_id"]: k["public_key"] for k in client.get("/v1/pack-keys").json()["keys"]}
    assert rp.check(pack, trusted, datetime.fromisoformat(pack["created_at"]))[0]
    cell = next(iter(pack["cells"]))
    fc = client.get(f"/v1/regions/mumbai/cells/{cell}/routes").json()
    assert fc["type"] == "FeatureCollection" and fc["features"]
    kinds = {f["properties"]["kind"] for f in fc["features"]}
    assert "shelter" in kinds
    for f in fc["features"]:
        if f["properties"]["kind"] == "least_exposed":
            assert f["properties"]["safe"] is False
    # the line a phone rebuilds from the shared fragments is the stored line (to ~1 m)
    for row in pack["cells"][cell]["none"]:
        feat = next(
            f for f in fc["features"]
            if f["properties"]["profile"] == "none" and f["properties"]["kind"] == row[0]
        )  # fmt: skip
        stored = [(lat, lon) for lon, lat in feat["geometry"]["coordinates"]]
        stored = [p for i, p in enumerate(stored) if i == 0 or p != stored[i - 1]]
        rebuilt = rp.unroll(pack, row[5])
        assert len(rebuilt) == len(stored)
        assert np.abs(np.array(rebuilt) - np.array(stored)).max() <= 1.5e-5  # polyline: 1e-5

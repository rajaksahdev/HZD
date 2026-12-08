"""Stage 39: the offline escape map. A signed street map per region (models/map_pack.py, checked by
the route pack code with its own format) and guidance along a route on the phone
(relay/escape.py, mirrored by the app's Kotlin core on the shared vectors)."""

import hashlib
import json
import math
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import shapely
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

import regions
from alerts import keys
from api.db import engine
from api.main import app
from models import map_pack as mp
from models import route_pack as rp
from relay import escape
from scripts import android_vectors as av

ROOT = Path(__file__).resolve().parents[1]
VECTORS = json.loads(av.OUT.read_text(encoding="utf-8"))
NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)


# --- The map file ------------------------------------------------------------------------------


def test_road_classes():
    assert mp.road_class("primary") == "major" and mp.road_class("motorway") == "major"
    assert mp.road_class("residential") == "minor" and mp.road_class("service") == "minor"
    assert mp.road_class("footway") == "path" and mp.road_class("steps") == "path"
    assert mp.road_class("construction") is None and mp.road_class("proposed") is None


def test_lines_are_merged_simplified_and_stable():
    a = shapely.LineString([(72.80, 19.00), (72.801, 19.0000001), (72.802, 19.00)])
    b = shapely.LineString([(72.802, 19.00), (72.803, 19.001)])  # meets a at its end
    dot = shapely.LineString([(72.9, 19.1), (72.9000001, 19.1000001)])  # under 1 m: dropped
    out = mp.lines_of([b, a, dot])
    assert len(out) == 1  # a and b merged; the near-straight middle point simplified away
    pts = rp.decode(out[0])
    assert pts[0] == (19.0, 72.8) and pts[-1] == (19.001, 72.803) and len(pts) == 3
    assert mp.lines_of([a, b, dot]) == out and mp.lines_of([]) == []


def _map(key, **over):
    roads = {"major": [rp.encode([(19.0, 72.8), (19.01, 72.81)])], "minor": [], "path": []}
    body = mp.body_for("mumbai", roads, [], [["K-W", "K/W", [rp.encode([(19.1, 72.8),
                       (19.11, 72.81)])]]], (72.7, 18.9, 73.0, 19.3), 1, NOW)  # fmt: skip
    body.update(over)
    return rp.sign(body, key)


def test_a_map_is_signed_with_the_pack_key_and_checked_as_its_own_format():
    key = av.test_key("pack")
    trusted = {rp.pack_keys.key_id(keys.public_raw(key)): av.b64(key)}
    signed = _map(key)
    assert signed["key_id"].startswith("hzp-") and "OpenStreetMap" in signed["note"]
    assert mp.check(signed, trusted, NOW) == (True, "accepted")
    assert datetime.fromisoformat(signed["expires_at"]) - NOW == timedelta(days=mp.EXPIRY_DAYS)
    assert mp.check(signed, trusted, NOW + timedelta(days=181)) == (False, "expired")
    moved = json.loads(json.dumps(signed))
    moved["roads"]["major"] = []  # a road taken off the map
    assert mp.check(moved, trusted, NOW) == (False, "bad signature")
    # Never one for the other: a map is not a route pack, a route pack not a map.
    assert rp.check(signed, trusted, NOW) == (False, "not a route pack")
    pack = av.sample_pack(key)
    assert mp.check(pack, trusted, NOW, 0) == (False, "not a map pack")
    # And never with the alert key.
    alert_key = av.test_key("alert")
    body = {k: v for k, v in signed.items() if k not in ("key_id", "signature")}
    forged = {**body, "key_id": keys.key_id(keys.public_raw(alert_key))}
    forged["signature"] = keys.sign(alert_key, forged)
    assert mp.check(forged, trusted, NOW) == (False, "unknown key")


def _db():
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except OperationalError:
        pytest.skip("database not running")


def test_every_region_has_a_built_map_that_passes_and_fits_a_phone():
    _db()
    with engine.connect() as conn:
        rows = conn.execute(text(
            "SELECT DISTINCT ON (region_id) region_id, path, bytes, sha256, roads FROM map_packs "
            "ORDER BY region_id, sequence DESC")).fetchall()  # fmt: skip
    if not rows:
        pytest.skip("no maps built: python -m models.map_pack --all")
    assert {r[0] for r in rows} == set(regions.names())
    trusted = rp.pack_keys.trusted()
    for region, path, size, sha, roads in rows:
        f = mp.settings.processed_dir / path
        raw = f.read_bytes()
        assert hashlib.sha256(raw).hexdigest() == sha and len(raw) == size
        assert size < 5_000_000, region  # the largest, Nepal, is about 3.5 MB
        m = rp.read(f)
        assert mp.check(m, trusted, datetime.fromisoformat(m["created_at"])) == (True, "accepted")
        assert m["region"] == region and sum(len(v) for v in m["roads"].values()) == roads
        assert len(m["areas"]) >= 1 and "OpenStreetMap" in m["note"]


def test_api_serves_the_latest_map_as_built():
    _db()
    c = TestClient(app)
    info = c.get("/v1/regions/mumbai/map-pack/info")
    if info.status_code == 404:
        pytest.skip("no Mumbai map built")
    j = info.json()
    assert j["key_id"].startswith("hzp-") and "OpenStreetMap" in j["note"] and "path" not in j
    r = c.get("/v1/regions/mumbai/map-pack")
    assert r.status_code == 200 and r.headers["x-pack-sequence"] == str(j["sequence"])
    assert hashlib.sha256(r.content).hexdigest() == j["sha256"] == r.headers["x-pack-sha256"]
    assert c.get("/v1/regions/atlantis/map-pack").status_code == 404


# --- Guidance along a route ------------------------------------------------------------------


def _at(line, x, y):
    return escape.from_local(x, y, line[0][0], line[0][1])


def test_guidance_on_an_l_shaped_route():
    # 300 m north, then 200 m east: a right turn at (0, 300).
    lat0, lon0 = 19.0, 72.8
    line = [escape.from_local(x, y, lat0, lon0) for x, y in ((0, 0), (0, 300), (200, 300))]
    g = escape.guide(line, *_at(line, 5, 100), walk_min=10)
    assert g["state"] == "on_route" and abs(g["off_m"] - 5) < 0.01
    assert abs(g["along_m"] - 100) < 0.01 and abs(g["total_m"] - 500) < 0.01
    assert abs(g["left_min"] - 8.0) < 0.01  # 400 of 500 m left of a 10-minute walk
    assert g["turn"] == "right" and abs(g["next_turn_m"] - 200) < 0.01
    # The arrow points at the line 30 m ahead: 5 m west and 30 m north of the person.
    assert abs(g["bearing"] - (360 - math.degrees(math.atan2(5, 30)))) < 0.01
    # Past the corner: east, and no turn before the end.
    g = escape.guide(line, *_at(line, 100, 300), walk_min=10)
    assert 85 < g["bearing"] < 95 and g["next_turn_m"] is None and g["turn"] is None
    # Off the line, then at the end.
    g = escape.guide(line, *_at(line, 60, 100), walk_min=10)
    assert g["state"] == "off_route" and abs(g["off_m"] - 60) < 0.01
    assert escape.guide(line, *_at(line, 190, 305), walk_min=10)["state"] == "arrived"
    # A left turn the other way round.
    back = list(reversed(line))
    g = escape.guide(back, *_at(line, 150, 300), walk_min=10)
    assert g["turn"] == "left"
    with pytest.raises(ValueError):
        escape.guide(line[:1], 19.0, 72.8, 10)


def test_local_projection_round_trips():
    for lat, lon in ((19.07, 72.87), (27.33, 88.61), (11.6, 76.08)):
        x, y = escape.to_local(lat + 0.01, lon + 0.02, lat, lon)
        back = escape.from_local(x, y, lat, lon)
        assert abs(back[0] - lat - 0.01) < 1e-12 and abs(back[1] - lon - 0.02) < 1e-12


# --- The shared vectors ----------------------------------------------------------------------


def test_map_vectors_are_python_verdicts():
    trusted = VECTORS["pack_trusted"]
    names = []
    for c in VECTORS["maps"]:
        check = rp.check if c.get("as") == "route_pack" else mp.check
        got = check(c["pack"], trusted, datetime.fromisoformat(c["now"]), c["last_sequence"])
        assert got == (c["ok"], c["reason"]), c["name"]
        names.append(c["name"])
    assert "a route pack offered as a map" in names and "a map offered as a route pack" in names
    assert "signed with the alert key" in names


def test_escape_vectors_are_python_guidance():
    pack = VECTORS["packs"][0]["pack"]
    states = set()
    for r in VECTORS["escape"]:
        line = rp.unroll(pack, r["line"])
        for c in r["cases"]:
            want = {k: v for k, v in c.items() if k not in ("lat", "lon")}
            assert escape.guide(line, c["lat"], c["lon"], r["minutes"]) == want
            states.add(c["state"])
    assert states == {"on_route", "off_route", "arrived"} and len(VECTORS["escape"]) == 3
    rules = VECTORS["escape_rules"]
    assert rules["off_route_m"] == escape.OFF_ROUTE_M and rules["turn_deg"] == escape.TURN_DEG


# --- The app -----------------------------------------------------------------------------------


def test_the_escape_screen_works_offline_and_sends_nothing():
    app_src = ROOT / "android" / "app" / "src" / "main" / "kotlin" / "org" / "hazardlens" / "app"
    screen = (app_src / "EscapeActivity.kt").read_text("utf-8")
    alarm = (app_src / "AlarmActivity.kt").read_text("utf-8")
    # No network on this screen: it reads the held, checked files only.
    for word in ("URL(", "HttpURLConnection", "http://", "https://"):
        assert word not in screen
    assert 'PackStore(File(filesDir, "maps"), trusted, RoutePack.MAP_FORMAT)' in screen
    assert "routes.status(region, now).ok" in screen and "maps.status(region, now)" in screen
    assert "Escape.guide(" in screen and "TestBanner()" in screen
    assert "OpenStreetMap contributors" in screen  # the ODbL attribution is always shown
    assert "openEscape(this@AlarmActivity" in alarm

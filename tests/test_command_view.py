"""Stage 41: the command center API is read-only, TEST, and agrees with the tables under it."""

import ast
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api import command_view
from api.main import app

ROOT = Path(__file__).resolve().parents[1]
client = TestClient(app)


def _db_ready() -> bool:
    try:
        return client.get("/v1/regions/mumbai/command").status_code == 200
    except Exception:  # noqa: BLE001
        return False


needs_db = pytest.mark.skipif(not _db_ready(), reason="database with built packs not running")


def test_only_get_routes_and_no_alert_imports():
    for r in command_view.router.routes:
        assert r.methods == {"GET"}, r.path
    tree = ast.parse((ROOT / "api/command_view.py").read_text(encoding="utf-8"))
    mods = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    mods |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert not any(m and (m.startswith("alerts") or m.startswith("replay")) for m in mods)
    assert "TEST" in command_view.NOTE and "operator console" in command_view.NOTE
    assert "never an alert" in command_view.COUNTDOWN_NOTE


def test_unknown_region_is_404():
    assert client.get("/v1/regions/atlantis/command").status_code == 404
    assert client.get("/v1/regions/atlantis/lakes").status_code == 404


@needs_db
def test_mumbai_picture_matches_the_tables():
    j = client.get("/v1/regions/mumbai/command").json()
    assert j["test"] is True and j["people"] > 10_000_000
    sp = j["safe_places"]
    assert 0 < sp["safe"] <= sp["candidates"] and sp["safe_hospitals"] <= sp["hospitals"]
    g = client.get("/v1/regions/mumbai/safe-places/gaps").json()
    assert j["gaps"]["cells"] == g["cells"] and abs(j["gaps"]["people"] - g["people"]) <= g["cells"]
    walks = j["walks"]
    assert set(walks) == {"none", "flood", "landslide"}
    for w in walks.values():
        assert 0 <= w["within_30_min"] <= w["within_60_min"] <= w["within_60_min_any"] <= 1
    assert walks["none"]["crossing_flagged_road"] == 0
    assert walks["none"]["within_30_min"] >= walks["flood"]["within_30_min"]
    busy = j["busiest_shelters"]
    assert busy == sorted(busy, key=lambda b: -b["people_nearest"])
    assert j["route_pack"]["sequence"] >= 1 and j["lakes"] is None


@needs_db
def test_hill_lakes_and_countdown():
    lakes = client.get("/v1/regions/sikkim/lakes").json()
    assert lakes["count"] > 0 and all(x["lat"] is not None for x in lakes["lakes"])
    top = max(lakes["lakes"], key=lambda x: x["people_3h"])
    r = client.get(f"/v1/regions/sikkim/lakes/{top['gl_id']}/countdown").json()
    assert r["test"] is True and r["type"] == "FeatureCollection" and r["features"]
    fast = [f["properties"]["fast_h"] for f in r["features"]]
    assert fast == sorted(fast)  # cells come in arrival order
    for f in r["features"]:
        p = f["properties"]
        assert p["slow_h"] >= p["fast_h"] >= 0
    within_3h = sum(f["properties"]["people"] or 0 for f in r["features"]
                    if f["properties"]["fast_h"] <= 3)  # fmt: skip
    assert within_3h == pytest.approx(top["people_3h"], abs=len(r["features"]))
    assert client.get("/v1/regions/sikkim/lakes/GL000000E00000N/countdown").status_code == 404


@needs_db
def test_cell_lookup():
    r = client.get("/v1/regions/mumbai/cell", params={"lat": 19.07, "lon": 72.88}).json()
    assert r["cell_id"].startswith("88") and r["people"] > 0
    assert (
        client.get("/v1/regions/mumbai/cell", params={"lat": 27.3, "lon": 88.6}).status_code == 404
    )
    assert client.get("/v1/regions/mumbai/cell", params={"lat": 99, "lon": 0}).status_code == 422


def test_web_view_has_no_actions_and_a_test_tag():
    src = (ROOT / "web/src/Command.jsx").read_text(encoding="utf-8")
    assert "method:" not in src and "POST" not in src
    words = (ROOT / "web/src/words.js").read_text(encoding="utf-8")
    assert "TEST · planning picture · not a warning" in words

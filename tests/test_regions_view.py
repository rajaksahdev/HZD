"""Region packs on the map: GET /v1/regions and the outline, events and replay routes.

The routes read the live and replay databases only. Tests skip when the database is down or a
pack was not built, replayed or given events (python -m regions.build, pipelines.events, replay).
"""

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

import regions
from api import main, regions_view
from api.db import engine

LEVELS = {"green", "yellow", "orange", "red"}
WEB = Path(__file__).parents[1] / "web" / "src"


@pytest.fixture(scope="module")
def client():
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1 FROM regions LIMIT 1"))
    except OperationalError:
        pytest.skip("database not running")
    return TestClient(main.app)


@pytest.fixture(scope="module")
def listed(client):
    r = client.get("/v1/regions")
    assert r.status_code == 200
    return r.json()


def _built(listed, name):
    pack = next(p for p in listed["regions"] if p["name"] == name)
    if not pack["built"]:
        pytest.skip(f"run python -m regions.build --region {name}")
    return pack


def test_every_pack_is_listed_with_mumbai_first_and_only_mumbai_live(listed):
    names = [p["name"] for p in listed["regions"]]
    assert sorted(names) == regions.names()
    assert names[0] == "mumbai"
    assert [p["name"] for p in listed["regions"] if p["live"]] == ["mumbai"]
    assert "TEST" in listed["note"]


@pytest.mark.parametrize("name", regions.names())
def test_pack_facts_match_region_yaml_and_cells(client, listed, name):
    pack = _built(listed, name)
    yaml = regions.load(name)
    assert pack["title"] == yaml.title
    assert pack["bbox"] == list(yaml.bbox)
    assert pack["languages"] == list(yaml.languages)
    with engine.connect() as conn:
        cells = conn.execute(
            text(
                "SELECT count(*) FROM region_cells rc JOIN cells c USING (cell_id) "
                "WHERE rc.region_id = :r AND c.res = 8"
            ),
            {"r": name},
        ).scalar_one()
    assert pack["cells"] == cells > 0
    assert pack["districts"], "every pack has at least one district"


@pytest.mark.parametrize("name", regions.names())
def test_outline_has_the_district_polygons(client, listed, name):
    _built(listed, name)
    body = client.get(f"/v1/regions/{name}/outline").json()
    layers = {f["properties"]["layer"] for f in body["features"]}
    assert "district" in layers
    if name == "mumbai":
        assert sum(f["properties"]["layer"] == "ward" for f in body["features"]) == 24
    for f in body["features"]:
        assert f["geometry"]["type"] in {"Polygon", "MultiPolygon"}


@pytest.mark.parametrize("name", regions.names())
def test_event_days_say_what_the_replay_issued_or_why_not(client, listed, name):
    pack = _built(listed, name)
    body = client.get(f"/v1/regions/{name}/events").json()
    days = body["days"]
    if not days:
        pytest.skip(f"run python -m pipelines.events --region {name}")
    assert [d["day"] for d in days] == sorted((d["day"] for d in days), reverse=True)
    assert sum(d["events"] for d in days) + body["undated"] == pack["events"]
    for d in days:
        assert d["events"] >= 1 and d["kinds"]
        if d["replay"]:
            assert d["why_not"] is None
            assert d["replay"]["max_level"] in LEVELS
            assert 0 <= d["replay"]["cells_orange"] <= d["replay"]["event_cells"]
            assert d["replay"]["mode"] in {"forecast", "observed_as_forecast"}
        elif d["hazard"] is None:
            assert d["why_not"] == "no_rule"  # avalanche: no rain rule
        else:
            assert d["why_not"] == "no_rain"
    assert sum(1 for d in days if d["replay"]) == pack["replayed_days"]


@pytest.mark.parametrize("name", regions.names())
def test_replay_cells_add_up_and_are_test(client, listed, name):
    _built(listed, name)
    days = [d for d in client.get(f"/v1/regions/{name}/events").json()["days"] if d["replay"]]
    if not days:
        pytest.skip(f"no replayed event day in {name} (python -m replay --events)")
    d = max(days, key=lambda x: x["replay"]["pack_orange"])
    r = client.get(f"/v1/regions/{name}/replay", params={"day": d["day"], "hazard": d["hazard"]})
    assert r.status_code == 200
    body = r.json()
    s = body["summary"]
    assert s["is_test"] is True and "TEST" in body["note"]
    assert s["run_id"] == d["replay"]["run_id"]
    assert sum(s["counts"].values()) == s["cells"]
    assert (
        len(body["features"]) == s["counts"]["yellow"] + s["counts"]["orange"] + s["counts"]["red"]
    )
    assert s["counts"]["orange"] + s["counts"]["red"] == d["replay"]["pack_orange"]
    assert all(f["properties"]["severity"] in LEVELS - {"green"} for f in body["features"])
    assert 0 <= s["people_orange"] <= s["people"]


def test_unknown_pack_and_unreplayed_day_are_404(client):
    for path in ("outline", "events"):
        assert client.get(f"/v1/regions/atlantis/{path}").status_code == 404
    assert (
        client.get(
            "/v1/regions/atlantis/replay", params={"day": "2024-07-30", "hazard": "flood"}
        ).status_code
        == 404
    )
    r = client.get(
        "/v1/regions/wayanad/replay", params={"day": "1990-01-01", "hazard": "landslide"}
    )
    assert r.status_code == 404
    r = client.get("/v1/regions/wayanad/replay", params={"day": "2024-07-30", "hazard": "heat"})
    assert r.status_code == 422


def test_region_routes_are_read_only():
    routes = regions_view.router.routes
    assert all(r.path.startswith("/v1/regions") for r in routes)
    assert len(routes) == 4
    assert all(r.methods == {"GET"} for r in routes)


def test_area_words_exist_in_every_language_for_every_pack():
    """words.js: the area page's labels are in en, hi and mr, with a short name and title for
    every region pack, and the same {placeholders} in each language."""
    words = (WEB / "words.js").read_text(encoding="utf-8")
    blocks = re.split(r"^  (en|hi|mr): \{$", words, flags=re.M)
    langs = dict(zip(blocks[1::2], blocks[2::2], strict=True))
    assert set(langs) == {"en", "hi", "mr"}
    for key in ("areaShort", "areaTitle"):
        for lang, body in langs.items():
            part = body.split(f"    {key}: {{", 1)[1].split("\n    }", 1)[0]
            for name in regions.names():
                assert f"{name}:" in part, f"{lang} {key} misses {name}"
    for key in ("regionHead", "regionScore", "ofCells", "caught", "missed", "notReplayed"):
        found = {}
        for lang, body in langs.items():
            line = re.search(rf"^    {key}: \"(.*)\",$", body, flags=re.M)
            assert line, f"{lang} misses {key}"
            found[lang] = sorted(re.findall(r"\{(\w+)\}", line.group(1)))
        assert found["en"] == found["hi"] == found["mr"], key

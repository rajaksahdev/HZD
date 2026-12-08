"""Stage 38: privacy-preserving targeting. The server broadcasts each alert to its region's
Firebase topic (TEST and live apart); every phone works out its own H3 cell, looks up its wards in
the signed route pack and decides itself (relay/alarm.py, mirrored by the app's Kotlin core).
Neither the phone's position nor its cell ever leaves the phone."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import h3
import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from alerts import keys as alert_keys
from alerts import render
from api.db import SessionLocal, engine
from api.schemas import Alert, MessageType, Severity
from delivery import channels
from delivery.send import region_texts, regions_for
from models import route_pack as rp
from relay import alarm, attack
from relay.device import Packet, Phone
from scripts import android_vectors as av

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "android" / "app" / "src" / "main" / "kotlin" / "org" / "hazardlens" / "app"
VECTORS = json.loads(av.OUT.read_text(encoding="utf-8"))
NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)


# --- The rule on the phone ----------------------------------------------------------------------


def test_a_phone_acts_only_on_alerts_for_its_own_wards():
    red = {"ward_id": "K-W", "severity": "red", "message_type": "alert"}
    assert alarm.action(red, {"K-W"}) == "ring"
    assert alarm.action(red, {"K-W", "L"}) == "ring"  # a cell on a ward border
    assert alarm.action(red, {"L"}) == "elsewhere"
    assert alarm.action(red, set()) == "elsewhere"  # a cell in no ward of the region
    # Unknown place: every alert of the region counts (warn rather than miss).
    assert alarm.action(red, None) == "ring"
    # An alert the phone already shows follows it after a move: update and cancel still count.
    assert alarm.action({**red, "message_type": "update"}, {"L"}, held=True) == "ring"
    assert alarm.action({**red, "message_type": "cancel"}, {"L"}, held=True) == "clear"
    assert alarm.action({**red, "message_type": "cancel"}, {"L"}) == "elsewhere"
    assert "elsewhere" in alarm.ACTIONS


def test_area_vectors_are_python_answers():
    a = VECTORS["areas"]
    now = datetime.fromisoformat(a["now"])
    names = [r["name"] for r in a["runs"]]
    assert {"in K-W", "elsewhere (L)", "unknown place", "moved from K-W to L"} <= set(names)
    for run in a["runs"]:
        phone, shown = Phone(5), set()
        for c in run["cases"]:
            ok, why = phone.check(Packet(c["body"], 0), a["trusted"], now)
            assert (ok, why) == (c["ok"], c["reason"]), run["name"]
            areas = None if c["areas"] is None else set(c["areas"])
            act = (
                alarm.action(c["body"], areas, held=c["body"]["alert_id"] in shown) if ok else None
            )
            assert act == c["action"], run["name"]
            if act == "clear":
                shown.discard(c["body"]["alert_id"])
            elif act not in (None, "elsewhere"):
                shown.add(c["body"]["alert_id"])
    by = {r["name"]: [c["action"] for c in r["cases"]] for r in a["runs"]}
    assert by["elsewhere (L)"] == ["elsewhere"] * 3
    assert by["moved from K-W to L"] == ["notify", "ring", "clear"]
    assert by["moved from L to K-W"] == ["elsewhere", "ring", "clear"]


def test_cell_vectors_are_python_h3_res8():
    cells = VECTORS["cells"]
    assert len(cells) == 60 and len({c["region"] for c in cells}) == 6
    for c in cells:
        assert h3.latlng_to_cell(c["lat"], c["lon"], 8) == c["cell"]


# --- The signed area map in the route pack -----------------------------------------------------


def _small_body(areas=None):
    places = [{"place_id": "osm:w1", "name": "school", "category": "school", "lat": 19.0,
               "lon": 72.8, "capacity": 300, "safe": True}]  # fmt: skip
    routes = [{"cell_id": "88608b0001fffff", "profile": "none", "kind": "shelter",
               "place_id": "osm:w1", "road_km": 0.2, "walk_min": 3, "flagged_m": 0,
               "frag": 0}]  # fmt: skip
    fragments = {("none", "shelter", 0): {"line": [(19.0, 72.8), (19.001, 72.801)], "next": None}}
    return rp.body_for("mumbai", ["none"], routes, fragments, places, 4, NOW, areas=areas,
                       area_layer="ward" if areas else None)  # fmt: skip


def test_area_map_is_signed_with_the_pack_and_tampering_fails():
    key = av.test_key("pack")
    trusted = {rp.pack_keys.key_id(alert_keys.public_raw(key)): av.b64(key)}
    signed = rp.sign(_small_body({"K-W": ["88608b0001fffff"], "A": ["88608b0003fffff"]}), key)
    assert signed["area_layer"] == "ward"
    assert rp.check(signed, trusted, NOW, 3) == (True, "accepted")
    assert rp.areas_of(signed, "88608b0001fffff") == {"K-W"}
    assert rp.areas_of(signed, "88608b0009fffff") == set()
    moved = json.loads(json.dumps(signed))
    moved["areas"]["K-W"].append("88608b0003fffff")  # someone redraws the wards
    assert rp.check(moved, trusted, NOW, 3)[0] is False
    # A pack without a map (built before Stage 38) is unchanged and still accepted.
    old = rp.sign(_small_body(), key)
    assert "areas" not in old and rp.check(old, trusted, NOW, 3) == (True, "accepted")
    assert rp.areas_of(old, "88608b0001fffff") == set()


def test_built_mumbai_pack_maps_every_route_cell_to_a_ward():
    built = sorted(rp.OUT_DIR.glob("mumbai_*.json.gz"))
    if not built:
        pytest.skip("no Mumbai route pack: python -m models.route_pack --pack mumbai")
    pack = rp.read(built[-1])
    if "areas" not in pack:
        pytest.skip("Mumbai pack built before Stage 38: rebuild it")
    assert pack["area_layer"] == "ward" and len(pack["areas"]) == 24
    mapped = {c for cells in pack["areas"].values() for c in cells}
    assert set(pack["cells"]) <= mapped
    assert all(h3.get_resolution(c) == 8 for c in mapped)


# --- The region broadcast ----------------------------------------------------------------------


def _alert(is_test=True, kind="alert"):
    private = av.test_key("alert")
    now = datetime.now(UTC).replace(microsecond=0)
    body = attack.signed(
        private, alert_id=f"flood-K-W-{now:%Y%m%d%H%M%S}-s38", key_id=alert_keys.key_id(
            alert_keys.public_raw(private)), hazard="flood", ward_id="K-W", issued_at=now,
        expires_at=now + timedelta(hours=1), trust="high", is_test=is_test, sequence=1,
        severity=Severity("red"), message_type=MessageType(kind),
        action_code="ALL_CLEAR" if kind == "cancel" else "FLOOD_MOVE_UP",
    )  # fmt: skip
    return body, {body["key_id"]: av.b64(private)}


def test_topics_keep_test_and_live_apart():
    assert channels.topic_for("mumbai", True) == "hz-mumbai-test"
    assert channels.topic_for("mumbai", False) == "hz-mumbai"
    assert channels.topic_for("uttarakhand_alaknanda", True) == "hz-uttarakhand_alaknanda-test"
    for bad in ("Mumbai", "mum bai", "x" * 40, ""):
        with pytest.raises(ValueError):
            channels.topic_for(bad, True)


def test_broadcast_fits_firebase_and_carries_the_signed_body_and_each_language():
    body, trusted = _alert()
    raw = json.dumps(body)
    alert = Alert(**body)
    texts = [render.render(alert, lang) for lang in ("en", "hi", "mr")]
    data = channels.topic_data(raw, alert, texts)
    assert data["alert"] == raw and set(data) == {"v", "alert", "text_en", "text_hi", "text_mr"}
    assert all(isinstance(v, str) for v in data.values())
    assert len(json.dumps(data, ensure_ascii=False).encode()) <= channels.FCM_MAX_BYTES
    assert json.loads(data["text_mr"])["title"].startswith("TEST")
    assert Phone(6).check(Packet(json.loads(data["alert"]), 0), trusted, datetime.now(UTC))[0]
    # Too long for 4 KB: bodies are dropped, never the signed message or the titles.
    long = [t.model_copy(update={"instruction": "x" * 2000}) for t in texts]
    data = channels.topic_data(raw, alert, long)
    assert data["alert"] == raw
    assert len(json.dumps(data, ensure_ascii=False).encode()) <= channels.FCM_MAX_BYTES
    assert all(json.loads(data[f"text_{k}"])["title"] for k in ("en", "hi", "mr"))


class FakeFirebase:
    def __init__(self):
        self.requests = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return httpx.Response(200, json={"name": "projects/demo/messages/1"})

    def channel(self):
        client = httpx.Client(transport=httpx.MockTransport(self))
        return channels.FcmPush(
            token_source=lambda: "fake-access", project_id="demo", client=client
        )


def test_send_topic_posts_to_the_topic_with_no_device_in_it():
    body, _ = _alert()
    alert = Alert(**body)
    fake = FakeFirebase()
    r = fake.channel().send_topic("hz-mumbai-test", alert, [render.render(alert, "en")], 900,
                                  raw_body=json.dumps(body))  # fmt: skip
    assert r.status == "sent" and not r.gone and r.detail.startswith("hz-mumbai-test")
    msg = json.loads(fake.requests[0].content)["message"]
    assert msg["topic"] == "hz-mumbai-test" and "token" not in msg
    assert msg["android"]["priority"] == "HIGH" and msg["android"]["ttl"] == "900s"
    assert fake.channel().send_topic("../all", alert, [], 900, "{}").status == "failed"


def test_send_topic_without_firebase_is_skipped_not_faked(tmp_path, monkeypatch):
    monkeypatch.setenv("FCM_SERVICE_ACCOUNT_PATH", str(tmp_path / "missing.json"))
    body, _ = _alert()
    r = channels.FcmPush().send_topic("hz-mumbai-test", Alert(**body), [], 600, json.dumps(body))
    assert r.status == "skipped" and "NEEDS_FROM_ME item 6" in r.reason


def test_an_alerts_ward_finds_its_region_and_its_languages():
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except OperationalError:
        pytest.skip("database not running")
    with SessionLocal() as session:
        assert regions_for(session, "K-W") == ["mumbai"]
        assert regions_for(session, "NOT-A-WARD") == []
    body, _ = _alert()
    assert [t.language for t in region_texts(Alert(**body), "mumbai")] == ["en", "hi", "mr"]


# --- What the app sends (nothing about where it is) --------------------------------------------


def test_the_app_never_sends_its_place_and_uses_the_server_topic_names():
    section = (APP / "AlertsSection.kt").read_text("utf-8")
    center = (APP / "AlarmCenter.kt").read_text("utf-8")
    # The pull asks for the whole region; no ward, cell or position goes in a request.
    assert 'http("$api/v1/alerts")' in section and "ward_id=" not in section
    for url in [line for line in section.splitlines() if 'http("' in line]:
        assert "cell" not in url and "lat" not in url and "lon" not in url
    # The cell is worked out on the phone; the topic names match delivery/channels.topic_for.
    assert "Cells.at(loc.latitude, loc.longitude)" in section
    assert '"hz-$region-test"' in section and "subscribeToTopic(topic)" in section
    # The filter reads the wards from a checked pack only, and a refused message is not shown.
    assert "store.status(region, OffsetDateTime.now()).ok" in center
    assert "receive(body, OffsetDateTime.now(), myAreas(context))" in center
    manifest = (APP.parents[3] / "AndroidManifest.xml").read_text("utf-8")
    assert "ACCESS_BACKGROUND_LOCATION" not in manifest  # only while the app is open

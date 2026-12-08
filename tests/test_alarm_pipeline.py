"""Stage 37: alarm pipeline. Server side: signed alerts to the app through Firebase (tested on a
fake Firebase; the real project is NEEDS_FROM_ME item 6). Phone side: relay/alarm.py, which the
app's Kotlin core mirrors on the shared vectors."""

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, text
from sqlalchemy.exc import OperationalError

from alerts import keys as alert_keys
from alerts import render
from api.db import AlertMessage, Delivery, SessionLocal, Subscriber, engine
from api.main import app
from api.schemas import MessageType, Severity
from delivery import channels, keys
from delivery import subscribers as subs
from delivery.send import Service
from relay import alarm, attack
from relay.device import Packet, Phone
from scripts import android_vectors as av

TOKEN = "fake-token:" + "A" * 140  # the shape of a Firebase registration token; not a real one
VECTORS = json.loads(av.OUT.read_text(encoding="utf-8"))


# --- The rule -------------------------------------------------------------------------------


def test_only_red_rings_and_a_cancel_clears():
    assert alarm.action({"severity": "red", "message_type": "alert"}) == "ring"
    assert alarm.action({"severity": "red", "message_type": "update"}) == "ring"
    for level in ("orange", "yellow", "green"):
        assert alarm.action({"severity": level, "message_type": "update"}) == "notify"
    assert alarm.action({"severity": "red", "message_type": "cancel"}) == "clear"
    assert alarm.RING_LEVELS == {"red"}  # decided 2026-12-08


def test_vector_actions_match_python_in_order():
    a = VECTORS["alerts"]
    phone, now = Phone(1), datetime.fromisoformat(a["now"])
    seen = []
    for c in a["sequence"]:
        ok, _ = phone.check(Packet(c["body"], 0), a["trusted"], now)
        assert c["action"] == (alarm.action(c["body"]) if ok else None), c["name"]
        if c["name"].startswith("alarm:"):
            seen.append(c["action"])
    assert seen == ["notify", "ring", "notify", "clear", None]


def test_app_trusts_only_alert_keys_for_alerts():
    store = json.loads(av.APP_ALERT_KEYS.read_text(encoding="utf-8"))["keys"]
    assert store and all(k.startswith("hzd-") for k in store)
    test_ids = set(VECTORS["alerts"]["trusted"]) | set(VECTORS["pack_trusted"])
    assert not set(store) & test_ids


# --- The Firebase channel on a fake Firebase ---------------------------------------------------


def _signed(severity="red", kind="alert", seq=1, minutes=60):
    private = av.test_key("alert")
    now = datetime.now(UTC).replace(microsecond=0)
    body = attack.signed(
        private, alert_id=f"flood-K-W-{now:%Y%m%d%H%M%S%f}-s37", key_id=alert_keys.key_id(
            alert_keys.public_raw(private)), hazard="flood", ward_id="K-W", issued_at=now,
        expires_at=now + timedelta(minutes=minutes), trust="high", is_test=True, sequence=seq,
        severity=Severity(severity), message_type=MessageType(kind),
        action_code="ALL_CLEAR" if kind == "cancel" else "FLOOD_MOVE_UP",
    )  # fmt: skip
    trusted = {body["key_id"]: av.b64(private)}
    return body, trusted


class FakeFirebase:
    """httpx transport standing in for fcm.googleapis.com."""

    def __init__(self, status=200, error=None):
        self.status, self.error, self.requests = status, error, []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.status == 200:
            return httpx.Response(200, json={"name": "projects/demo/messages/0:123"})
        return httpx.Response(self.status, json={"error": self.error or {}})

    def channel(self):
        client = httpx.Client(transport=httpx.MockTransport(self))
        return channels.FcmPush(token_source=lambda: "fake-access", client=client,
                                project_id="demo")  # fmt: skip


def _text(body):
    from api.schemas import Alert

    return render.render(Alert(**body), "mr")


def test_message_carries_the_signed_body_and_the_phone_rings():
    body, trusted = _signed("red")
    fake = FakeFirebase()
    raw = json.dumps(body)
    from api.schemas import Alert

    r = fake.channel().send({"token": TOKEN}, Alert(**body), _text(body), 3600, raw_body=raw)
    assert r.status == "sent"
    req = fake.requests[0]
    assert req.url.host == channels.FCM_HOST and req.url.path == "/v1/projects/demo/messages:send"
    assert req.headers["authorization"] == "Bearer fake-access"
    msg = json.loads(req.content)["message"]
    assert msg["token"] == TOKEN and msg["android"]["priority"] == "HIGH"
    assert msg["android"]["collapse_key"] == body["alert_id"]
    data = msg["data"]
    assert all(isinstance(v, str) for v in data.values())
    assert len(json.dumps(data, ensure_ascii=False).encode()) <= channels.FCM_MAX_BYTES
    received = json.loads(data["alert"])
    phone = Phone(2)
    assert phone.check(Packet(received, 0), trusted, datetime.now(UTC)) == (True, "accepted")
    assert alarm.action(received) == "ring"
    shown = json.loads(data["text"])
    assert shown["lang"] == "mr" and shown["title"].startswith("TEST")


def test_firebase_errors_end_or_retry():
    body, _ = _signed("orange")
    from api.schemas import Alert

    alert, text_ = Alert(**body), _text(body)
    gone = FakeFirebase(404, {"status": "NOT_FOUND", "details": [{"errorCode": "UNREGISTERED"}]})
    r = gone.channel().send({"token": TOKEN}, alert, text_, 600)
    assert r.status == "failed" and r.gone
    busy = FakeFirebase(503, {"status": "UNAVAILABLE"})
    r = busy.channel().send({"token": TOKEN}, alert, text_, 600)
    assert r.status == "failed" and not r.gone  # retried on the next run
    r = FakeFirebase().channel().send({"token": "short"}, alert, text_, 600)
    assert r.status == "failed" and r.gone


def test_without_the_service_account_it_is_skipped_not_faked(tmp_path, monkeypatch):
    monkeypatch.setenv("FCM_SERVICE_ACCOUNT_PATH", str(tmp_path / "missing.json"))
    body, _ = _signed()
    from api.schemas import Alert

    r = channels.FcmPush().send({"token": TOKEN}, Alert(**body), _text(body), 600)
    assert r.status == "skipped" and "NEEDS_FROM_ME item 6" in r.reason


# --- Registration and delivery through the database ----------------------------------------


@pytest.fixture
def db():
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except OperationalError:
        pytest.skip("database not running")
    if not keys.CONTACT_PATH.exists() or not keys.pepper():
        pytest.skip("no delivery keys: python -m delivery.keys --new")
    made = {"subscribers": [], "alerts": []}
    yield made
    with SessionLocal.begin() as session:
        session.execute(delete(Delivery).where(Delivery.alert_id.in_(made["alerts"])))
        session.execute(delete(Subscriber).where(Subscriber.id.in_(made["subscribers"])))
        session.execute(text("DELETE FROM alert_messages WHERE alert_id = ANY(:a)"),
                        {"a": made["alerts"]})  # fmt: skip


def test_api_registers_a_phone_sealed_and_refuses_bad_input(db):
    client = TestClient(app)
    r = client.post("/v1/devices/register", json={"token": TOKEN, "wards": ["k-w"],
                                                  "lang": "hi", "consent": True})  # fmt: skip
    assert r.status_code == 200, r.text
    j = r.json()
    db["subscribers"].append(j["subscriber_id"])
    assert j["wards"] == ["K-W"] and j["test"] is True
    with SessionLocal() as session:
        row = session.get(Subscriber, j["subscriber_id"])
        assert row.channel == "fcm" and TOKEN not in row.sealed and row.hint == "android app"
    bad = {"token": TOKEN, "wards": ["K-W"], "consent": False}
    assert client.post("/v1/devices/register", json=bad).status_code == 422
    bad = {"token": "x" * 120 + " ;", "wards": ["K-W"], "consent": True}
    assert client.post("/v1/devices/register", json=bad).status_code == 422
    assert client.post("/v1/devices/unregister", json={"token": TOKEN}).json() == {"ended": True}


def test_a_red_test_alert_reaches_the_registered_phone_and_rings(db, monkeypatch):
    from delivery import send

    real = send.subs.for_ward
    monkeypatch.setattr(send.subs, "for_ward", lambda session, ward: [
        s for s in real(session, ward) if s.id in db["subscribers"]])  # fmt: skip
    body, trusted = _signed("red")
    db["alerts"].append(body["alert_id"])
    fake = FakeFirebase()
    with SessionLocal.begin() as session:
        sub = subs.subscribe(session, "fcm", {"token": TOKEN}, ["K-W"], "en", True)
        db["subscribers"].append(sub.id)
        session.execute(
            text(
                "INSERT INTO alert_messages (alert_id, sequence, message_type, hazard, ward_id, "
                "severity, trust, action_code, expires_at, is_test, status, created_at, "
                "issued_at, body) VALUES (:a, 1, 'alert', 'flood', 'K-W', 'red', 'high', "
                "'FLOOD_MOVE_UP', :e, true, 'issued', :n, :n, :b)"
            ),
            {"a": body["alert_id"], "e": body["expires_at"], "n": body["issued_at"],
             "b": json.dumps(body)},
        )  # fmt: skip
        message = session.scalars(
            select(AlertMessage).where(AlertMessage.alert_id == body["alert_id"])
        ).one()

        class NoCap:
            def publish(self, conn, alert):
                return channels.Result("skipped", "not in this test")

        service = Service(cap=NoCap(), fcm=fake.channel())
        rows = service.deliver(session, message, datetime.now(UTC))
        assert {(r.channel, r.status) for r in rows} == {
            ("cap", "skipped"),
            ("fcm_topic", "sent"),  # Stage 38: the region broadcast goes out as well
            ("fcm", "sent"),
        }
    sent = [json.loads(r.content)["message"] for r in fake.requests]
    assert [m.get("topic") for m in sent if "topic" in m] == ["hz-mumbai-test"]
    direct = next(m for m in sent if "token" in m)
    received = json.loads(direct["data"]["alert"])
    assert received == body  # byte for byte what the engine stored
    phone = Phone(3)
    assert phone.check(Packet(received, 0), trusted, datetime.now(UTC)) == (True, "accepted")
    assert alarm.action(received) == "ring"


def test_delivery_never_reads_the_alert_signing_key():
    from pathlib import Path

    src = (Path(__file__).resolve().parents[1] / "delivery" / "channels.py").read_text("utf-8")
    assert "signing_key" not in src.lower() and "alert_key" not in src.lower()


def test_the_app_checks_every_alert_before_showing_it():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "android"
    app_src = root / "app" / "src" / "main" / "kotlin" / "org" / "hazardlens" / "app"
    center = (app_src / "AlarmCenter.kt").read_text("utf-8")
    service = (app_src / "HazardMessagingService.kt").read_text("utf-8")
    core = (root / "core/src/main/kotlin/org/hazardlens/core/Alarm.kt").read_text("utf-8")
    # One way in: the inbox check, and nothing is shown for a refused message.
    assert "inbox(context).receive(body" in center
    assert "if (!decision.verdict.ok) return decision" in center
    assert service.count("AlarmCenter.handle(") == 1 and 'message.data["alert"]' in service
    # Only red rings; alert keys only (never pack keys), as relay/alarm.py.
    assert 'val RING_LEVELS = setOf("red")' in core and 'const val KEY_PREFIX = "hzd-"' in core
    # The two trust stores never mix, and Firebase config is never committed.
    packs = json.loads(av.APP_KEYS.read_text("utf-8"))["keys"]
    alerts_ = json.loads(av.APP_ALERT_KEYS.read_text("utf-8"))["keys"]
    assert all(k.startswith("hzp-") for k in packs) and not set(packs) & set(alerts_)
    assert "app/google-services.json" in (root / ".gitignore").read_text("utf-8")

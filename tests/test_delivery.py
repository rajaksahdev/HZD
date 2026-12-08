"""Stage 18: delivery to the CAP feed, simulated SMS and web push, logged by channel."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from cryptography.exceptions import InvalidTag
from sqlalchemy import delete, select, text
from sqlalchemy.exc import OperationalError

from alerts import render
from api.db import Delivery, SessionLocal, Subscriber, engine
from api.schemas import MessageType
from delivery import channels, keys, seal
from delivery import subscribers as subs
from delivery.send import PER_HOUR, Service
from delivery.testpush import Receiver

# --- Pure parts ----------------------------------------------------------------------------


def test_seal_round_trip_and_tamper():
    private = seal.new_key()
    sealed = seal.seal(seal.public_b64(private), {"number": "+919876543210"})
    assert "9876543210" not in sealed
    assert seal.open_sealed(private, sealed) == {"number": "+919876543210"}
    with pytest.raises(InvalidTag):
        seal.open_sealed(seal.new_key(), sealed)  # another key cannot open it
    eph, nonce, box = sealed.split(".")
    with pytest.raises(InvalidTag):  # a changed byte is caught
        seal.open_sealed(
            private, ".".join([eph, nonce, box[:-2] + ("A" if box[-2] != "A" else "B") + box[-1]])
        )


def test_lookup_is_keyed_and_stable():
    a = seal.lookup("pepper-1", "sms", "+919876543210")
    assert a == seal.lookup("pepper-1", "sms", "+919876543210")
    assert a != seal.lookup("pepper-2", "sms", "+919876543210")
    assert a != seal.lookup("pepper-1", "webpush", "+919876543210")
    with pytest.raises(ValueError):
        seal.lookup("", "sms", "x")


def test_sms_encoding_and_segments():
    assert channels.sms_encoding("Orange alert: K/West") == "GSM-7"
    assert channels.sms_encoding("ऑरेंज अलर्ट") == "UCS-2"
    assert channels.sms_segments("a" * 160) == 1 and channels.sms_segments("a" * 161) == 2
    assert channels.sms_segments("अ" * 70) == 1 and channels.sms_segments("अ" * 71) == 2
    assert channels.sms_segments("{" * 80) == 1 and channels.sms_segments("{" * 81) == 2


@pytest.mark.parametrize("lang", render.LANGUAGES)
def test_sms_text_fits_and_keeps_the_essentials(lang):
    for alert in render.samples():
        text = render.render(alert, lang)
        body = channels.sms_text(text, alert.is_test)
        assert channels.sms_segments(body) <= 3
        assert text.headline.split(":")[0].replace("·", "-") in body
        assert body.startswith(text.notes[0].rstrip("।.")[:10])  # TEST comes first


def test_english_sms_stays_in_the_cheap_encoding():
    text = render.render(render.samples()[0], "en")
    assert channels.sms_encoding(channels.sms_text(text, True)) == "GSM-7"


def test_phone_numbers_and_masks():
    assert subs.normalise_phone("98765 43210") == "+919876543210"
    assert subs.normalise_phone("+91 98765-43210") == "+919876543210"
    for bad in ("12345", "+15551234567", "+910123456789"):
        with pytest.raises(subs.Refused):
            subs.normalise_phone(bad)
    assert channels.mask_phone("+919876543210") == "+91 •••••• 3210"


def test_push_endpoints_are_limited_to_push_services(monkeypatch):
    monkeypatch.delenv("DELIVERY_ALLOW_LOCAL_PUSH", raising=False)
    assert channels.push_host_allowed("https://fcm.googleapis.com/fcm/send/abc")
    assert channels.push_host_allowed("https://updates.push.services.mozilla.com/wpush/v2/x")
    assert channels.push_host_allowed("https://db5p.notify.windows.com/w/?token=x")
    assert not channels.push_host_allowed("http://fcm.googleapis.com/x")  # not https
    assert not channels.push_host_allowed("https://evil.example/fcm.googleapis.com")
    assert not channels.push_host_allowed("https://fcm.googleapis.com.evil.example/x")
    assert not channels.push_host_allowed("http://127.0.0.1:9/x")
    monkeypatch.setenv("DELIVERY_ALLOW_LOCAL_PUSH", "1")
    assert channels.push_host_allowed("http://127.0.0.1:9/x")


def test_web_push_is_encrypted_and_signed(monkeypatch):
    if not keys.VAPID_PATH.exists():
        pytest.skip("no VAPID key: python -m delivery.keys --new")
    monkeypatch.setenv("DELIVERY_ALLOW_LOCAL_PUSH", "1")
    alert = render.samples()[0]
    with Receiver() as receiver:
        sub = receiver.subscription()
        result = channels.WebPush(keys.VAPID_PATH).send(sub, alert, render.render(alert, "hi"), 600)
        got = receiver.messages()
    assert result.status == "sent"
    assert (
        len(receiver.received) == 1 and b"\xe0\xa4" not in receiver.received[0]["body"]
    )  # no plain Devanagari
    assert got[0]["vapid"] and got[0]["ttl"] == "600"
    assert got[0]["payload"]["lang"] == "hi" and got[0]["payload"]["tag"] == alert.alert_id


def test_push_payload_for_a_cancel():
    cancel = render.samples()[-1]
    assert cancel.message_type == MessageType.CANCEL
    payload = channels.push_payload(cancel, render.render(cancel, "en"))
    assert payload["body"].startswith("Flood alert for ward") and payload["title"].startswith(
        "TEST"
    )


# --- With the database ---------------------------------------------------------------------


@pytest.fixture
def db(monkeypatch, tmp_path):
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except OperationalError:
        pytest.skip("database not running")
    if not keys.CONTACT_PATH.exists() or not keys.pepper():
        pytest.skip("no delivery keys: python -m delivery.keys --new")
    monkeypatch.setenv("DELIVERY_ALLOW_LOCAL_PUSH", "1")
    made = {"subscribers": [], "alerts": []}
    yield made
    with SessionLocal.begin() as session:
        session.execute(delete(Delivery).where(Delivery.alert_id.in_(made["alerts"])))
        session.execute(delete(Subscriber).where(Subscriber.id.in_(made["subscribers"])))
        session.execute(
            text("DELETE FROM alert_messages WHERE alert_id = ANY(:a)"), {"a": made["alerts"]}
        )


def _issue(session, made, ward="K-W", message_type="alert", sequence=1, minutes=60):
    """An issued TEST message, as the engine stores it (signature not needed here)."""
    now = datetime.now(UTC).replace(microsecond=0)
    base = render.samples()[0]
    alert_id = made["alerts"][0] if made["alerts"] else f"test-{datetime.now(UTC):%H%M%S%f}"
    if alert_id not in made["alerts"]:
        made["alerts"].append(alert_id)
    alert = base.model_copy(
        update={
            "alert_id": alert_id,
            "ward_id": ward,
            "sequence": sequence,
            "issued_at": now,
            "expires_at": now + timedelta(minutes=minutes),
            "message_type": MessageType(message_type),
            "action_code": "ALL_CLEAR" if message_type == "cancel" else base.action_code,
        }
    )
    session.execute(
        text(
            "INSERT INTO alert_messages (alert_id, sequence, message_type, hazard, ward_id, "
            "severity, trust, action_code, onset, expires_at, is_test, status, created_at, "
            "issued_at, body) VALUES (:a, :s, :t, 'flood', :w, 'orange', 'high', :c, :o, :e, "
            "true, 'issued', :n, :n, :b)"
        ),
        {
            "a": alert_id,
            "s": sequence,
            "t": message_type,
            "w": ward,
            "c": alert.action_code,
            "o": alert.onset,
            "e": alert.expires_at,
            "n": now,
            "b": json.dumps(alert.model_dump(mode="json")),
        },
    )
    return alert


class FakeCap:
    name = "cap"

    def __init__(self):
        self.published = []

    def publish(self, conn, alert):
        self.published.append((alert.alert_id, alert.sequence))
        return channels.Result("sent", detail="fake.xml")


class FakeFcm:
    """Stands in for Firebase (Stage 37-38), so these tests never reach a real project."""

    name = "fcm"

    def __init__(self):
        self.topics = []

    def send(self, contact, alert, text, ttl, raw_body=None):
        return channels.Result("sent", detail="fake")

    def send_topic(self, topic, alert, texts, ttl, raw_body):
        self.topics.append((topic, alert.alert_id, alert.sequence))
        return channels.Result("sent", detail=topic)


def _service(tmp_path, **kw):
    return Service(
        sms=kw.get("sms") or channels.SimulatedSMS(outbox=tmp_path / "outbox.jsonl"),
        push=channels.WebPush(keys.VAPID_PATH),
        cap=kw.get("cap") or FakeCap(),
        fcm=kw.get("fcm") or FakeFcm(),
    )


def test_one_alert_reaches_three_channels_and_is_logged(db, tmp_path, monkeypatch):
    from delivery import send

    # Only this test's subscribers: demo subscribers may follow the same wards.
    real = send.subs.for_ward
    monkeypatch.setattr(
        send.subs,
        "for_ward",
        lambda session, ward: [s for s in real(session, ward) if s.id in db["subscribers"]],
    )
    with Receiver() as receiver, SessionLocal.begin() as session:
        a = subs.subscribe(session, "sms", {"number": "+919000000101"}, ["K-W"], "mr", True)
        b = subs.subscribe(session, "webpush", receiver.subscription(), ["K-W", "L"], "hi", True)
        c = subs.subscribe(
            session, "sms", {"number": "+919000000102"}, ["A"], "en", True
        )  # other ward
        db["subscribers"] += [a.id, b.id, c.id]
        assert "9000000101" not in a.sealed and a.hint == "+91 •••••• 0101"
        message = _issue(session, db)
        session.flush()
        service = _service(tmp_path)
        rows = service.deliver(session, _row(session, message), datetime.now(UTC))
        by_channel = {(r.channel, r.subscriber_id): r.status for r in rows}
        assert by_channel == {
            ("cap", None): "sent",
            ("fcm_topic", None): "sent",  # Stage 38: the TEST broadcast to Mumbai's phones
            ("sms", a.id): "sent",
            ("webpush", b.id): "sent",
        }
        assert service.fcm.topics == [("hz-mumbai-test", message.alert_id, 1)]
        again = service.deliver(session, _row(session, message), datetime.now(UTC))
        assert again == []  # each message goes once per subscriber and channel
        outbox = [
            json.loads(line) for line in (tmp_path / "outbox.jsonl").read_text("utf-8").splitlines()
        ]
        assert (
            len(outbox) == 1
            and outbox[0]["to"] == "+91 •••••• 0101"
            and outbox[0]["language"] == "mr"
        )
        assert receiver.messages()[0]["payload"]["lang"] == "hi"


def _row(session, alert):
    from api.db import AlertMessage

    return session.scalars(
        select(AlertMessage).where(
            AlertMessage.alert_id == alert.alert_id, AlertMessage.sequence == alert.sequence
        )
    ).one()


def test_failures_retry_then_stop_and_expired_or_live_only_are_skipped(db, tmp_path):
    with SessionLocal.begin() as session:
        a = subs.subscribe(session, "sms", {"number": "+919000000103"}, ["K-W"], "en", True)
        live = subs.subscribe(
            session, "sms", {"number": "+919000000104"}, ["K-W"], "en", True, test=False
        )
        db["subscribers"] += [a.id, live.id]
        message = _issue(session, db)
        session.flush()
        failing = _service(
            tmp_path, sms=channels.SimulatedSMS(outbox=tmp_path / "o.jsonl", fail=True)
        )
        for _ in range(4):
            failing.deliver(session, _row(session, message), datetime.now(UTC))
        row = session.scalars(select(Delivery).where(Delivery.subscriber_id == a.id)).one()
        assert row.status == "failed" and row.attempts == 3  # tried three times, then left
        other = session.scalars(select(Delivery).where(Delivery.subscriber_id == live.id)).one()
        assert other.status == "skipped" and "TEST" in other.reason
        late = _issue(session, db, sequence=2, message_type="update")
        rows = _service(tmp_path).deliver(
            session, _row(session, late), datetime.now(UTC) + timedelta(hours=2)
        )
        assert {r.status for r in rows if r.subscriber_id == a.id} == {"skipped"}


def test_rate_limit_spares_cancels(db, tmp_path):
    with SessionLocal.begin() as session:
        a = subs.subscribe(session, "sms", {"number": "+919000000105"}, ["K-W"], "en", True)
        db["subscribers"].append(a.id)
        service = _service(tmp_path)
        now = datetime.now(UTC)
        for seq in range(1, PER_HOUR + 2):
            _issue(session, db, sequence=seq, message_type="alert" if seq == 1 else "update")
        _issue(session, db, sequence=PER_HOUR + 2, message_type="cancel")
        session.flush()
        statuses = []
        for seq in range(1, PER_HOUR + 3):
            alert = render.samples()[0].model_copy(
                update={"alert_id": db["alerts"][0], "sequence": seq}
            )
            rows = service.deliver(session, _row(session, alert), now)
            statuses += [r.status for r in rows if r.subscriber_id == a.id]
        assert statuses[:PER_HOUR] == ["sent"] * PER_HOUR
        assert statuses[PER_HOUR] == "skipped" and statuses[-1] == "sent"  # the cancel still goes


def test_subscriptions_need_consent_known_wards_and_end_cleanly(db):
    with SessionLocal.begin() as session:
        with pytest.raises(subs.Refused):
            subs.subscribe(session, "sms", {"number": "+919000000106"}, ["K-W"], "en", False)
        with pytest.raises(subs.Refused):
            subs.subscribe(session, "sms", {"number": "+919000000106"}, ["Z-Q"], "en", True)
        with pytest.raises(subs.Refused):
            subs.subscribe(
                session,
                "webpush",
                {"endpoint": "https://evil.example/x", "keys": {}},
                ["A"],
                "en",
                True,
            )
        a = subs.subscribe(session, "sms", {"number": "+919000000106"}, ["K-W"], "en", True)
        again = subs.subscribe(session, "sms", {"number": "9000000106"}, ["L"], "hi", True)
        db["subscribers"].append(a.id)
        assert again.id == a.id and again.wards == "L"  # the same number updates its subscription
        assert subs.unsubscribe(session, "sms", "+919000000106") and a.sealed == "" and not a.active
        b = subs.subscribe(
            session,
            "sms",
            {"number": "+919000000107"},
            ["A"],
            "en",
            True,
            now=datetime.now(UTC) - timedelta(days=91),
        )
        db["subscribers"].append(b.id)
        assert subs.purge(session) >= 1
        session.refresh(b)
        assert not b.active and b.sealed == ""


# --- API -----------------------------------------------------------------------------------


def test_api_push_subscribe_validates_and_seals(db):
    from fastapi.testclient import TestClient

    from api import main

    client = TestClient(main.app)
    assert client.get("/v1/push/key").json()["public_key"].startswith("B")  # uncompressed point
    bad = {"endpoint": "https://evil.example/x", "keys": {"p256dh": "x" * 87, "auth": "y" * 22}}
    body = {"subscription": bad, "wards": ["K-W"], "lang": "mr", "consent": True}
    assert client.post("/v1/push/subscribe", json=body).status_code == 422
    with Receiver() as receiver:
        good = receiver.subscription()
        no_consent = {**body, "subscription": good, "consent": False}
        assert client.post("/v1/push/subscribe", json=no_consent).status_code == 422
        resp = client.post("/v1/push/subscribe", json={**body, "subscription": good})
        assert resp.status_code == 200 and resp.json()["wards"] == ["K-W"]
        db["subscribers"].append(resp.json()["subscriber_id"])
        with SessionLocal() as session:
            row = session.get(Subscriber, resp.json()["subscriber_id"])
            assert good["endpoint"] not in row.sealed and good["keys"]["auth"] not in row.sealed
        ended = client.post("/v1/push/unsubscribe", json={"endpoint": good["endpoint"]})
        assert ended.json() == {"ended": True}


def test_api_cap_feed_and_delivery_log(db, tmp_path):
    from xml.etree import ElementTree as ET

    from fastapi.testclient import TestClient

    from api import main

    with SessionLocal.begin() as session:
        message = _issue(session, db)
    client = TestClient(main.app)
    feed = client.get("/v1/feed/cap.atom")
    assert feed.headers["content-type"].startswith("application/atom+xml")
    ns = {"a": "http://www.w3.org/2005/Atom"}
    entries = ET.fromstring(feed.text).findall("a:entry", ns)
    mine = [e for e in entries if message.alert_id in e.findtext("a:id", namespaces=ns)]
    assert mine and mine[0].findtext("a:title", namespaces=ns).startswith("TEST. ")
    href = mine[0].find("a:link", ns).get("href")
    assert href.endswith(f"/v1/alerts/{message.alert_id}/cap?sequence=1")
    log = client.get("/v1/deliveries", params={"alert_id": message.alert_id}).json()
    assert log == {"by_channel": {}, "deliveries": []}

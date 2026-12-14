"""Stage 40: after-alert status, SMS fallback through the gateway phone, drills.

Pure parts (reading replies, gateway signatures) run anywhere; the rest needs the database and
the delivery keys, and cleans up every row it makes."""

import json
import secrets
from datetime import UTC, datetime, timedelta

import h3
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from alerts import engine as alert_engine
from alerts import keys as alert_keys
from alerts import operators
from api.db import SessionLocal, Subscriber, engine
from api.main import app
from api.schemas import MessageType, Severity
from delivery import channels, fallback, gateway, keys, outbox, seal
from delivery import subscribers as subs
from relay import attack
from scripts import android_vectors as av
from status import replies

NUMBER = "+919800000040"  # not a real subscriber: the 98000 block is unallocated test space
OTHER = "+919800000041"


# --- Reading replies (pure) ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "said, meant",
    [
        ("SAFE", "safe"),
        ("i am safe", "safe"),
        ("Safe, no problem", "safe"),
        ("ok", "safe"),
        ("saef", "safe"),  # two letters swapped
        ("सुरक्षित", "safe"),
        ("मी सुखरूप आहे", "safe"),
        ("surakshit hai", "safe"),
        ("HELP", "help"),
        ("hepl", "help"),
        ("help! water in the house", "help"),
        ("मदद चाहिए", "help"),
        ("मदत हवी", "help"),
        ("SOS", "help"),
        ("not safe", "help"),
        ("सुरक्षित नहीं", "help"),
        ("safe but need help for my mother", "help"),  # help wins
        ("hello", None),
        ("what is this", None),
        ("", None),
    ],
)
def test_replies_are_read_in_three_languages(said, meant):
    assert replies.parse(said) == meant


def test_reply_texts_are_marked_test_and_fall_back_to_english():
    assert replies.reply_for(None, "mr").startswith("TEST HazardLens:")
    assert "112" in replies.reply_for("help", "en")
    assert replies.reply_for("safe", "xx") == replies.reply_for("safe", "en")
    assert not replies.reply_for("safe", "en", is_test=False).startswith("TEST")


# --- Gateway signatures (pure) ------------------------------------------------------------------


def test_gateway_signature_refuses_tampering_and_old_requests():
    key, body, t = secrets.token_bytes(32), b'{"max":5}', 1_800_000_000
    good = gateway.sign(key, "POST", "/gateway/outbox", t, body)
    assert gateway.verify(key, "POST", "/gateway/outbox", str(t), good, body, t + 10) is None
    assert gateway.verify(key, "POST", "/gateway/outbox", str(t), good, b'{"max":9}', t) == (
        "bad signature"
    )
    assert gateway.verify(key, "POST", "/gateway/sent", str(t), good, body, t) == "bad signature"
    assert gateway.verify(key, "POST", "/gateway/outbox", str(t), good, body, t + 301) == "stale"
    assert gateway.verify(key, "POST", "/gateway/outbox", None, None, body, t) == "unsigned"
    other = secrets.token_bytes(32)
    assert gateway.verify(other, "POST", "/gateway/outbox", str(t), good, body, t) is not None


def test_gateway_vectors_match_python():
    v = json.loads(av.OUT.read_text(encoding="utf-8"))["gateway"]
    key = bytes.fromhex(v["key"])
    assert v["window"] == gateway.WINDOW
    for c in v["cases"]:
        body = c["body"].encode("utf-8")
        assert gateway.string_to_sign(c["method"], c["path"], c["time"], body) == c["string"]
        assert gateway.sign(key, c["method"], c["path"], c["time"], body) == c["sign"]


def test_pairing_never_puts_the_key_on_a_command_line():
    calls = gateway.pair_calls("SERIAL", "http://127.0.0.1:8030")
    flat = " ".join(" ".join(c) for c in calls)
    assert "exec-in" in calls[0] and gateway.KEY_FILE in flat
    assert "--es key" not in flat and "key " not in flat.replace(gateway.KEY_FILE, "")


# --- Database ---------------------------------------------------------------------------------


@pytest.fixture
def db(monkeypatch):
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1 FROM app_devices LIMIT 1"))
    except OperationalError:
        pytest.skip("database not running")
    if not keys.CONTACT_PATH.exists() or not keys.pepper():
        pytest.skip("no delivery keys: python -m delivery.keys --new")
    monkeypatch.setenv("SMS_DAILY_CAP", "1000")
    monkeypatch.delenv("ALERTS_LIVE", raising=False)
    since = datetime.now(UTC).replace(microsecond=0) - timedelta(seconds=1)
    made = {"alerts": [], "devices": [], "subscribers": [], "keys": [], "since": since}
    yield made
    with engine.begin() as conn:
        a, d, s = made["alerts"], made["devices"], made["subscribers"]
        conn.execute(
            text("DELETE FROM sms_inbox WHERE alert_id = ANY(:a) OR stored_at >= :t"),
            {"a": a, "t": made["since"]},
        )
        conn.execute(
            text("DELETE FROM sms_outbox WHERE alert_id = ANY(:a) OR subscriber_id = ANY(:s)"),
            {"a": a, "s": s},
        )
        conn.execute(
            text(
                "DELETE FROM alert_status WHERE alert_id = ANY(:a) OR device_id = "
                "ANY(:d) OR subscriber_id = ANY(:s) OR (alert_id IS NULL AND "
                "received_at >= :t)"
            ),
            {"a": a, "d": d, "s": s, "t": made["since"]},
        )
        conn.execute(text("DELETE FROM deliveries WHERE alert_id = ANY(:a)"), {"a": a})
        conn.execute(text("DELETE FROM alert_messages WHERE alert_id = ANY(:a)"), {"a": a})
        conn.execute(  # a drill whose approval failed leaves its draft behind
            text(
                "DELETE FROM alert_messages WHERE run_id LIKE 'drill-%' AND status <> 'issued' "
                "AND created_at >= :t"
            ),
            {"t": made["since"]},
        )
        conn.execute(text("DELETE FROM app_devices WHERE device_id = ANY(:d)"), {"d": d})
        conn.execute(
            text("DELETE FROM subscribers WHERE id = ANY(:s) OR fallback_for = ANY(:d)"),
            {"s": s, "d": d},
        )
        conn.execute(
            text("DELETE FROM operator_actions WHERE operator = :o AND at >= :t"),
            {"o": operators.DRILL_OPERATOR, "t": made["since"]},
        )
        conn.execute(text("DELETE FROM alert_keys WHERE key_id = ANY(:k)"), {"k": made["keys"]})


def issued(
    made,
    severity="red",
    kind="alert",
    seq=1,
    ago=timedelta(0),
    ward="K-W",
    alert_id=None,
    is_test=True,
    run_id=None,
) -> dict:
    """An issued alert message in the database, signed with a throwaway key."""
    private = av.test_key("alert")
    now = datetime.now(UTC).replace(microsecond=0) - ago
    alert_id = alert_id or f"flood-{ward}-{secrets.token_hex(4)}-s40"
    body = attack.signed(
        private,
        alert_id=alert_id,
        key_id=alert_keys.key_id(alert_keys.public_raw(private)),
        hazard="flood",
        ward_id=ward,
        issued_at=now,
        expires_at=now + timedelta(hours=2),
        trust="high",
        is_test=is_test,
        sequence=seq,
        severity=Severity(severity),
        message_type=MessageType(kind),
        run_id=run_id,
        action_code="ALL_CLEAR" if kind == "cancel" else "FLOOD_MOVE_UP",
    )
    if alert_id not in made["alerts"]:
        made["alerts"].append(alert_id)
    with SessionLocal.begin() as session:
        session.execute(
            text(
                "INSERT INTO alert_messages (alert_id, sequence, message_type, hazard, ward_id, "
                "severity, trust, action_code, expires_at, is_test, status, created_at, "
                "issued_at, body, run_id) VALUES (:a, :s, :k, 'flood', :w, :v, 'high', :c, :e, "
                ":t, 'issued', :n, :n, :b, :r)"
            ),
            {
                "a": alert_id,
                "s": seq,
                "k": kind,
                "w": ward,
                "v": severity,
                "c": body["action_code"],
                "e": body["expires_at"],
                "t": is_test,
                "n": body["issued_at"],
                "b": json.dumps(body),
                "r": run_id,
            },
        )
    return body


def register(client, made, wards=("K-W",), sms=None, test=True):
    r = client.post(
        "/v1/checkin/register",
        json={"wards": list(wards), "lang": "mr", "consent": True, "test": test, "sms": sms},
    )
    assert r.status_code == 200, r.text
    j = r.json()
    made["devices"].append(j["device_id"])
    return j


def test_checkin_needs_consent_known_wards_and_a_valid_number(db):
    client = TestClient(app)
    bad = {"wards": ["K-W"], "lang": "en", "consent": False}
    assert client.post("/v1/checkin/register", json=bad).status_code == 422
    bad = {"wards": ["NOPE"], "lang": "en", "consent": True}
    assert client.post("/v1/checkin/register", json=bad).status_code == 422
    bad = {"wards": ["K-W"], "lang": "en", "consent": True, "sms": "12345"}
    assert client.post("/v1/checkin/register", json=bad).status_code == 422
    j = register(client, db, sms=NUMBER)
    assert j["wards"] == ["K-W"] and j["sms_fallback"].endswith("0040")
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT secret_hash FROM app_devices WHERE device_id = :d"), {"d": j["device_id"]}
        ).one()
        assert j["secret"] not in row.secret_hash  # only the hash is kept
        sub = conn.execute(
            text("SELECT id, sealed FROM subscribers WHERE fallback_for = :d"),
            {"d": j["device_id"]},
        ).one()
        assert NUMBER not in sub.sealed
    db["subscribers"].append(sub.id)


def test_receipts_and_answers_need_the_device_secret_and_its_own_ward(db):
    client = TestClient(app)
    dev = register(client, db)
    body = issued(db, "red")
    elsewhere = issued(db, "red", ward="L")
    base = {"device_id": dev["device_id"], "secret": dev["secret"]}
    r = client.post(
        "/v1/checkin/receipt",
        json={**base, "alert_id": body["alert_id"], "sequence": 1, "via": "push"},
    )
    assert r.status_code == 200 and r.json() == {"stored": True}
    again = client.post(
        "/v1/checkin/receipt", json={**base, "alert_id": body["alert_id"], "sequence": 1}
    )
    assert again.json() == {"stored": False}
    wrong = {**base, "secret": "x" * 40, "alert_id": body["alert_id"], "sequence": 1}
    assert client.post("/v1/checkin/receipt", json=wrong).status_code == 422
    other = {**base, "alert_id": elsewhere["alert_id"], "sequence": 1}
    assert client.post("/v1/checkin/receipt", json=other).status_code == 422
    cell = h3.latlng_to_cell(19.11, 72.84, 8)
    r = client.post(
        "/v1/checkin/status",
        json={**base, "alert_id": body["alert_id"], "status": "help", "cell": cell},
    )
    assert r.status_code == 200, r.text
    r2 = client.post(
        "/v1/checkin/status",
        json={**base, "alert_id": body["alert_id"], "status": "safe", "cell": cell},
    )
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT status, cell, hint FROM alert_status WHERE id = ANY(:i) ORDER BY id"),
            {"i": [r.json()["status_id"], r2.json()["status_id"]]},
        ).all()
    assert [(x.status, x.cell) for x in rows] == [("help", cell), ("safe", None)]
    assert rows[0].hint == "app"  # no number given at registration
    bad = {**base, "alert_id": body["alert_id"], "status": "help", "cell": "8928308280fffff"}
    assert client.post("/v1/checkin/status", json=bad).status_code == 422  # res 9, not 8
    live = issued(db, "red", is_test=False)
    r = client.post(
        "/v1/checkin/status", json={**base, "alert_id": live["alert_id"], "status": "safe"}
    )
    assert r.status_code == 422  # a TEST phone answers TEST alerts only
    assert client.post("/v1/checkin/unregister", json=base).json() == {"ended": True}
    assert (
        client.post(
            "/v1/checkin/status", json={**base, "alert_id": body["alert_id"], "status": "safe"}
        ).status_code
        == 422
    )


def _fallback_subscriber(made, device_id: str, number: str = NUMBER) -> Subscriber:
    with SessionLocal.begin() as session:
        sub = subs.subscribe(session, "sms", {"number": number}, ["K-W"], "en", True)
        sub.fallback_for = device_id
        made["subscribers"].append(sub.id)
        return sub.id


def _pass(at: datetime, alert_id: str):
    with SessionLocal.begin() as session:
        rows = fallback.run(session, at, channels.GatewaySMS(), alert_id)
        return [(r.channel, r.status, r.sequence) for r in rows]


def _texts(alert_id: str) -> list:
    with engine.connect() as conn:
        return conn.execute(
            text(
                "SELECT purpose, sequence, body, status FROM sms_outbox WHERE "
                "alert_id = :a ORDER BY id"
            ),
            {"a": alert_id},
        ).all()


def test_fallback_texts_only_after_the_delay_and_only_without_a_receipt(db):
    client = TestClient(app)
    quiet, heard = register(client, db), register(client, db)
    _fallback_subscriber(db, quiet["device_id"])
    _fallback_subscriber(db, heard["device_id"], OTHER)
    body = issued(db, "red")
    t0 = datetime.fromisoformat(body["issued_at"].replace("Z", "+00:00"))
    client.post(
        "/v1/checkin/receipt",
        json={
            "device_id": heard["device_id"],
            "secret": heard["secret"],
            "alert_id": body["alert_id"],
            "sequence": 1,
        },
    )
    assert _pass(t0 + timedelta(minutes=2), body["alert_id"]) == []  # red waits 3 minutes
    assert _pass(t0 + timedelta(minutes=3, seconds=5), body["alert_id"]) == [
        ("sms_fallback", "sent", 1)
    ]  # only the phone that did not confirm
    assert _pass(t0 + timedelta(minutes=6), body["alert_id"]) == []  # never twice
    texts = _texts(body["alert_id"])
    assert len(texts) == 1 and texts[0].purpose == "fallback" and texts[0].body.startswith("TEST")


def test_orange_waits_ten_minutes_updates_count_and_cancels_follow_texts(db):
    client = TestClient(app)
    dev = register(client, db)
    _fallback_subscriber(db, dev["device_id"])
    body = issued(db, "orange", ago=timedelta(minutes=9))
    t0 = datetime.fromisoformat(body["issued_at"].replace("Z", "+00:00"))
    assert _pass(t0 + timedelta(minutes=9, seconds=30), body["alert_id"]) == []
    assert _pass(t0 + timedelta(minutes=10, seconds=5), body["alert_id"]) == [
        ("sms_fallback", "sent", 1)
    ]
    # The phone then catches up with #2: no text for #2. The cancel #3 follows the earlier text.
    issued(db, "red", "update", 2, alert_id=body["alert_id"])
    client.post(
        "/v1/checkin/receipt",
        json={
            "device_id": dev["device_id"],
            "secret": dev["secret"],
            "alert_id": body["alert_id"],
            "sequence": 2,
        },
    )
    now = datetime.now(UTC) + timedelta(minutes=4)
    assert _pass(now, body["alert_id"]) == []
    issued(db, "red", "cancel", 3, alert_id=body["alert_id"])
    assert _pass(now, body["alert_id"]) == [("sms_fallback", "sent", 3)]
    assert [t.sequence for t in _texts(body["alert_id"])] == [1, 3]


def test_a_cancel_is_not_texted_to_someone_never_texted_the_alert(db):
    client = TestClient(app)
    dev = register(client, db)
    _fallback_subscriber(db, dev["device_id"])
    body = issued(db, "red", "cancel", 2)
    assert _pass(datetime.now(UTC) + timedelta(minutes=5), body["alert_id"]) == []


def test_ordinary_delivery_leaves_fallback_subscribers_to_the_fallback_pass(db, monkeypatch):
    from delivery import send

    client = TestClient(app)
    dev = register(client, db)
    sid = _fallback_subscriber(db, dev["device_id"])
    real = send.subs.for_ward
    monkeypatch.setattr(send.subs, "for_ward", lambda s, w: [x for x in real(s, w) if x.id == sid])

    class Off:
        def publish(self, conn, alert):
            return channels.Result("skipped", "not in this test")

        def send_topic(self, *a, **k):
            return channels.Result("skipped", "not in this test")

    body = issued(db, "red")
    with SessionLocal.begin() as session:
        from api.db import AlertMessage

        m = session.query(AlertMessage).filter(AlertMessage.alert_id == body["alert_id"]).one()
        rows = send.Service(sms=channels.GatewaySMS(), cap=Off(), fcm=Off()).deliver(
            session, m, datetime.now(UTC)
        )
    assert {r.channel for r in rows} == {"cap", "fcm_topic"}  # no 'sms' row for the backup


def test_outbox_has_a_daily_cap_and_refuses_live_texts(db, monkeypatch):
    sealed = seal.seal(seal.public_b64(keys.load_contact()), {"number": NUMBER})
    now = datetime.now(UTC)
    alert_id = f"cap-{secrets.token_hex(4)}"
    db["alerts"].append(alert_id)
    with SessionLocal.begin() as session:
        used = outbox.sent_last_day(session, now)
        monkeypatch.setenv("SMS_DAILY_CAP", str(used + 1))
        outbox.queue(session, "reply", sealed, "+91 x 0040", "TEST hi", True, now, alert_id)
        with pytest.raises(outbox.CapReached):
            outbox.queue(session, "reply", sealed, "+91 x 0040", "TEST hi", True, now, alert_id)
        monkeypatch.setenv("SMS_DAILY_CAP", "1000")
        with pytest.raises(outbox.NotLive):
            outbox.queue(session, "reply", sealed, "+91 x 0040", "hi", False, now, alert_id)


# --- The SMS bridge ---------------------------------------------------------------------------


def _bridge(clock):
    from delivery import sms_bridge

    key = secrets.token_bytes(32)
    client = TestClient(sms_bridge.create_app(key=key, clock=clock, hosts=["testserver"]))

    def call(path, body=None, t=None, method="POST"):
        raw = json.dumps(body).encode() if body is not None else b""
        t = int(clock()) if t is None else t
        headers = {
            "x-hz-time": str(t),
            "x-hz-sign": gateway.sign(key, method, path, t, raw),
            "content-type": "application/json",
        }
        return client.request(method, path, content=raw, headers=headers)

    return client, call


def test_bridge_refuses_unsigned_and_stale_requests(db):
    now = datetime.now(UTC).timestamp()
    client, call = _bridge(lambda: now)
    assert client.post("/gateway/outbox", json={"max": 1}).status_code == 401
    assert call("/gateway/outbox", {"max": 1}, t=int(now) - 400).status_code == 401
    assert call("/gateway/ping", method="GET").status_code == 200


def test_bridge_hands_out_numbers_once_and_records_the_phone_report(db):
    client = TestClient(app)
    dev = register(client, db, sms=NUMBER)
    with engine.connect() as conn:
        db["subscribers"].append(
            conn.execute(
                text("SELECT id FROM subscribers WHERE fallback_for = :d"), {"d": dev["device_id"]}
            ).scalar()
        )
    body = issued(db, "red", ago=timedelta(minutes=4))
    _pass(datetime.now(UTC), body["alert_id"])
    now = datetime.now(UTC).timestamp()
    _, call = _bridge(lambda: now)
    with engine.connect() as conn:  # other queued texts (not ours) must not be sent by the test
        ours = conn.execute(
            text("SELECT id FROM sms_outbox WHERE alert_id = :a"), {"a": body["alert_id"]}
        ).scalar()
        conn.execute(
            text(
                "UPDATE sms_outbox SET status = 'claimed', claimed_at = now() "
                "WHERE status = 'queued' AND id <> :i"
            ),
            {"i": ours},
        )
        conn.commit()
    got = call("/gateway/outbox", {"max": 5}).json()["texts"]
    assert [(t["id"], t["to"]) for t in got] == [(ours, NUMBER)]
    assert call("/gateway/outbox", {"max": 5}).json()["texts"] == []  # claimed once
    assert call("/gateway/sent", {"id": ours, "ok": True, "detail": "1 part"}).status_code == 200
    assert call("/gateway/sent", {"id": ours, "ok": True}).status_code == 409
    assert _texts(body["alert_id"])[0].status == "sent"


def test_bridge_links_a_texted_reply_answers_it_and_keeps_unknown_numbers_unlinked(db):
    client = TestClient(app)
    dev = register(client, db, sms=NUMBER)
    with engine.connect() as conn:
        db["subscribers"].append(
            conn.execute(
                text("SELECT id FROM subscribers WHERE fallback_for = :d"), {"d": dev["device_id"]}
            ).scalar()
        )
    body = issued(db, "red")
    now = datetime.now(UTC).timestamp()
    _, call = _bridge(lambda: now)
    at = datetime.now(UTC).replace(microsecond=0).isoformat()
    r = call("/gateway/inbound", {"from": NUMBER[3:], "body": "मदत हवी", "received_at": at})
    j = r.json()
    assert r.status_code == 200 and j["verdict"] == "help" and j["alert_id"] == body["alert_id"]
    assert isinstance(j["reply"], int)  # a confirmation was queued
    again = call("/gateway/inbound", {"from": NUMBER, "body": "मदत हवी", "received_at": at})
    assert again.json()["duplicate"] is True
    stranger = call(
        "/gateway/inbound", {"from": "+919800000099", "body": "HELP", "received_at": at}
    ).json()
    assert stranger["verdict"] == "help" and stranger["alert_id"] is None
    assert stranger["reply"] is None  # the gateway never texts people who did not subscribe
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT alert_id, ward_id, sealed, hint FROM alert_status WHERE "
                "id = ANY(:i) ORDER BY id"
            ),
            {"i": [j["status_id"], stranger["status_id"]]},
        ).all()
    assert rows[0].ward_id == "K-W" and rows[1].alert_id is None
    assert all(NUMBER not in r.sealed and "9800000099" not in r.sealed for r in rows)
    replies_ = [t for t in _texts(body["alert_id"]) if t.purpose == "reply"]
    assert len(replies_) == 1 and "112" in replies_[0].body


# --- Drills -----------------------------------------------------------------------------------


@pytest.fixture
def drill_key(db, tmp_path, monkeypatch):
    from drills import operator

    monkeypatch.setattr(operator, "PATH", tmp_path / "drill_operator.json")
    private = Ed25519PrivateKey.generate()
    db["keys"].append(alert_keys.key_id(alert_keys.public_raw(private)))
    return private


def test_the_drill_operator_acts_on_test_drills_only(db, drill_key):
    from drills import operator

    with SessionLocal() as session:
        creds = operator.ensure(session, datetime.now(UTC))
        session.commit()
        assert creds["name"] == operators.DRILL_OPERATOR and "password" in creds
    plain = issued(db, "red", run_id="run-2026")  # a TEST alert from a forecast run
    drill_live = issued(db, "red", run_id="drill-x", is_test=False)
    for body in (plain, drill_live):
        with pytest.raises(alert_engine.DrillOnly):
            alert_engine.drill_guard(operators.DRILL_OPERATOR, body["is_test"], body["run_id"])
    alert_engine.drill_guard("a-person", False, None)  # people are unaffected
    with SessionLocal() as session:
        with pytest.raises(alert_engine.DrillOnly):
            alert_engine.cancel_as(
                session,
                plain["alert_id"],
                operators.DRILL_OPERATOR,
                "x",
                datetime.now(UTC),
                drill_key,
            )


def test_the_console_refuses_the_drill_operator(db):
    from console import auth

    with SessionLocal() as session:
        with pytest.raises(operators.LoginError, match="drill operator"):
            auth.start(session, operators.DRILL_OPERATOR, "anything", "000000", datetime.now(UTC))
        session.rollback()


def test_a_drill_runs_through_approval_and_forecast_runs_leave_it_alone(db, drill_key):
    from drills import report, run

    t0 = datetime.now(UTC).replace(microsecond=0)
    alert = run.start("k-w", "flood", "orange", 30, now=t0, private=drill_key)
    db["alerts"].append(alert.alert_id)
    assert alert.is_test and alert.severity == Severity.ORANGE and alert.ward_id == "K-W"
    up = run.update(alert.alert_id, "red", now=t0 + timedelta(seconds=31), private=drill_key)
    assert up.sequence == 2 and up.severity == Severity.RED
    with SessionLocal() as session:
        rows = session.execute(
            text(
                "SELECT sequence, approved_by, run_id, is_test FROM "
                "alert_messages WHERE alert_id = :a ORDER BY sequence"
            ),
            {"a": alert.alert_id},
        ).all()
        assert [(r.approved_by, r.is_test) for r in rows] == [(operators.DRILL_OPERATOR, True)] * 2
        assert rows[0].run_id.startswith("drill-")
        # A forecast run for the ward does not see the drill as the ward's alert.
        assert alert.alert_id not in {
            a.alert_id for a in alert_engine.active_alerts(session, alert.hazard, t0).values()
        }
        logged = session.execute(
            text(
                "SELECT count(*) FROM operator_actions WHERE operator = :o "
                "AND action = 'approve' AND ok AND at >= :t"
            ),
            {"o": operators.DRILL_OPERATOR, "t": db["since"]},
        ).scalar()
        assert logged >= 2
    end = run.cancel(alert.alert_id, now=t0 + timedelta(seconds=62), private=drill_key)
    assert end.message_type == MessageType.CANCEL
    with engine.connect() as conn:
        md = report.markdown(report.gather(conn, alert.alert_id))
    assert f"# Drill {alert.alert_id}" in md and "drill-operator" in md and "| 3 | cancel |" in md


def test_console_counts_check_ins_and_reveals_a_number_only_with_a_fresh_code(db, drill_key):
    from console.app import Clock, create_app

    name, password = f"test-s40-{secrets.token_hex(3)}", "a long test password"
    with SessionLocal.begin() as session:
        secret = operators.add(session, name, password)
    try:
        client = TestClient(app)
        dev = register(client, db, sms=NUMBER)
        with engine.connect() as conn:
            db["subscribers"].append(
                conn.execute(
                    text("SELECT id FROM subscribers WHERE fallback_for = :d"),
                    {"d": dev["device_id"]},
                ).scalar()
            )
        body = issued(db, "red")
        base = {"device_id": dev["device_id"], "secret": dev["secret"]}
        client.post(
            "/v1/checkin/receipt", json={**base, "alert_id": body["alert_id"], "sequence": 1}
        )
        sid = client.post(
            "/v1/checkin/status", json={**base, "alert_id": body["alert_id"], "status": "help"}
        ).json()["status_id"]
        console = TestClient(
            create_app(Clock(), private=drill_key, deliver=None, hosts=["testserver"]),
            headers={"x-hazardlens-console": "1"},
        )
        step = operators.step_of(datetime.now(UTC))
        r = console.post(
            "/api/login",
            json={"name": name, "password": password, "code": operators.code_at(secret, step)},
        )
        assert r.status_code == 200, r.text
        detail = console.get(f"/api/alerts/{body['alert_id']}").json()
        assert detail["checkins"]["confirmed"] == 1 and detail["checkins"]["help"] == 1
        row = next(h for h in detail["help"] if h["id"] == sid)
        assert row["has_number"] and NUMBER not in json.dumps(detail)  # masked only
        assert console.post("/api/reveal", json={"status_id": sid}).status_code == 422
        bad = console.post("/api/reveal", json={"status_id": sid, "code": "000000"})
        assert bad.status_code == 403
        good = console.post(
            "/api/reveal", json={"status_id": sid, "code": operators.code_at(secret, step + 1)}
        )
        assert good.status_code == 200 and good.json()["number"] == NUMBER
        with engine.connect() as conn:
            log = (
                conn.execute(
                    text(
                        "SELECT ok FROM operator_actions WHERE operator = :o AND "
                        "action = 'reveal' ORDER BY id"
                    ),
                    {"o": name},
                )
                .scalars()
                .all()
            )
        assert log == [False, True]
    finally:
        with engine.begin() as conn:
            for t in ("operator_sessions", "operator_actions"):
                conn.execute(text(f"DELETE FROM {t} WHERE operator = :o"), {"o": name})
            conn.execute(text("DELETE FROM operators WHERE name = :o"), {"o": name})


def test_the_drill_operator_waits_when_its_codes_are_spent(db, drill_key):
    from api.db import Operator
    from drills import operator

    now = datetime.now(UTC)
    with SessionLocal() as session:
        creds = operator.ensure(session, now)
        spent = operators.step_of(now) + operators.DRIFT
        session.get(Operator, operators.DRILL_OPERATOR).last_step = spent
        with pytest.raises(operators.LoginError, match="wait 30 s"):
            operator.login(session, creds, now)
        session.rollback()


def test_a_refused_drill_login_leaves_no_draft(db, drill_key):
    from api.db import Operator
    from drills import operator, run

    now = datetime.now(UTC).replace(microsecond=0)
    with SessionLocal() as session:
        operator.ensure(session, now)
        op = session.get(Operator, operators.DRILL_OPERATOR)
        old, op.last_step = op.last_step, operators.step_of(now) + operators.DRIFT
        session.commit()
    try:
        with pytest.raises(operators.LoginError, match="wait 30 s"):
            run.start("F-N", "flood", "red", 30, now=now, private=drill_key)
        with engine.connect() as conn:
            drafts = conn.execute(
                text(
                    "SELECT count(*) FROM alert_messages WHERE run_id LIKE 'drill-%' "
                    "AND created_at >= :t"
                ),
                {"t": db["since"]},
            ).scalar()
            refused = conn.execute(
                text(
                    "SELECT count(*) FROM operator_actions WHERE operator = :o AND "
                    "action = 'login' AND NOT ok AND at >= :t"
                ),
                {"o": operators.DRILL_OPERATOR, "t": db["since"]},
            ).scalar()
        assert drafts == 0 and refused == 1
    finally:
        with SessionLocal.begin() as session:
            session.get(Operator, operators.DRILL_OPERATOR).last_step = old


def test_the_drill_operator_is_ready_once_an_unused_code_comes(db, drill_key):
    from api.db import Operator
    from drills import operator

    now = datetime(2026, 12, 9, 12, 0, 10, tzinfo=UTC)
    step = operators.step_of(now)
    with SessionLocal() as session:
        operator.ensure(session, now)
        op = session.get(Operator, operators.DRILL_OPERATOR)
        op.last_step = step - 5
        assert operator.ready_at(session, now) == now
        op.last_step = step + operators.DRIFT  # this step's and the next step's codes are used
        ready = operator.ready_at(session, now)
        assert ready == datetime.fromtimestamp((step + 1) * operators.STEP, UTC)
        creds = operator.ensure(session, now)
        with pytest.raises(operators.LoginError):
            operator.login(session, creds, now)
        assert operator.login(session, creds, ready).name == operators.DRILL_OPERATOR
        session.rollback()

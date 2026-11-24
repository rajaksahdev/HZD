"""Stage 22: operator console. Offline: the clock and outcomes. With the database: an operator
logs in with both factors, approves a red draft, sees its reach, cancels it with a fresh code
as a false alarm, rejects a draft, and every step is in the log."""

import secrets
from datetime import UTC, datetime, timedelta

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from alerts import engine, keys, operators
from api.schemas import Severity
from console import auth, views
from console.app import HEADER, Clock, create_app

H = {HEADER: "1"}
PASSWORD = "long enough password"


def test_clock_acts_as_at_a_time_and_runs_on():
    walls = iter(
        [datetime(2026, 11, 24, 10, 0, tzinfo=UTC), datetime(2026, 11, 24, 10, 5, tzinfo=UTC)]
    )
    at = datetime(2025, 8, 19, 1, 30, tzinfo=UTC)
    clock = Clock(at, wall=lambda: next(walls))
    assert clock.simulated
    assert clock.acting() == at + timedelta(minutes=5)
    plain = Clock()
    assert not plain.simulated and abs(plain.acting() - datetime.now(UTC)) < timedelta(seconds=2)


@pytest.mark.parametrize(
    "hazard, by, yes, no, expected",
    [
        ("flood", None, 1, 0, "confirmed"),
        ("flood", "op", 1, 0, "confirmed"),  # a report outweighs the operator's call
        ("flood", "op", 0, 0, "false alarm (operator)"),
        ("flood", None, 0, 2, "not seen"),
        ("flood", None, 0, 0, "no reports"),
        ("heat", None, 0, 0, "no outcome data"),
        ("heat", "op", 0, 0, "false alarm (operator)"),
    ],
)
def test_outcome(hazard, by, yes, no, expected):
    assert views.outcome(hazard, by, yes, no) == expected


# --- With the database ----------------------------------------------------------------------


@pytest.fixture(scope="module")
def db():
    from api.db import SessionLocal, init_db
    from api.db import engine as db_engine

    try:
        init_db()
        with db_engine.connect() as conn:
            wards = (
                conn.execute(text("SELECT ward_id FROM wards ORDER BY ward_id LIMIT 2"))
                .scalars()
                .all()
            )
    except OperationalError:
        pytest.skip("database not running")
    if len(wards) < 2:
        pytest.skip("wards not loaded")
    tag = secrets.token_hex(4)
    made = {"runs": [], "operator": f"test-console-{tag}", "tag": tag, "wards": wards}
    made["subscriber"] = f"test{tag}"
    yield SessionLocal, db_engine, made
    with db_engine.begin() as conn:
        alert_ids = (
            conn.execute(
                text("SELECT DISTINCT alert_id FROM alert_messages WHERE run_id = ANY(:r)"),
                {"r": made["runs"]},
            )
            .scalars()
            .all()
        )
        conn.execute(text("DELETE FROM deliveries WHERE alert_id = ANY(:a)"), {"a": alert_ids})
        conn.execute(text("DELETE FROM alert_messages WHERE run_id = ANY(:r)"), {"r": made["runs"]})
        conn.execute(text("DELETE FROM risk_runs WHERE run_id = ANY(:r)"), {"r": made["runs"]})
        conn.execute(text("DELETE FROM subscribers WHERE id = :s"), {"s": made["subscriber"]})
        conn.execute(
            text("DELETE FROM operator_actions WHERE operator = :n"), {"n": made["operator"]}
        )
        conn.execute(text("DELETE FROM operators WHERE name = :n"), {"n": made["operator"]})
        if "key_id" in made:
            conn.execute(text("DELETE FROM alert_keys WHERE key_id = :k"), {"k": made["key_id"]})


def save_run(db, run_id, levels, issued, start):
    from api.db import RiskRun, WardRiskRow

    session_factory, _, made = db
    made["runs"].append(run_id)
    with session_factory.begin() as session:
        session.add(
            RiskRun(
                run_id=run_id,
                issued_at=issued,
                data_time=issued,
                rain_source="test",
                model="test",
                is_test=True,
            )
        )
        session.flush()
        for ward, level in levels.items():
            session.add(
                WardRiskRow(
                    ward_id=ward,
                    hazard="flood",
                    valid_from=start,
                    valid_to=start + timedelta(days=1),
                    probability=0.9,
                    severity=level.value,
                    trust="medium",
                    run_id=run_id,
                )
            )


def code(secret: str, step: int) -> str:
    return operators.code_at(secret, step)


def test_operator_approves_sees_reach_and_cancels(db, monkeypatch):
    from api.db import Delivery, Subscriber

    monkeypatch.setattr(engine, "over_target", lambda session, hazard: set())
    session_factory, db_engine, made = db
    a, b = made["wards"]
    private = Ed25519PrivateKey.generate()
    made["key_id"] = keys.key_id(keys.public_raw(private))
    t0 = datetime(2032, 7, 1, 0, 0, tzinfo=UTC)  # far ahead: nothing else is active then
    day = t0 - timedelta(hours=5, minutes=30)

    run1 = f"test-console-{made['tag']}-1"
    save_run(db, run1, {a: Severity.ORANGE, b: Severity.RED}, t0, day)
    out = engine.process_run(run1, now=t0, private=private)
    (red_draft, red_alert, _, _), = out["pending"]  # fmt: skip
    orange_alert = out["issued"][0][0]

    with session_factory.begin() as session:
        secret = operators.add(session, made["operator"], PASSWORD)
        session.add(
            Subscriber(
                id=made["subscriber"],
                channel="sms",
                sealed="sealed",
                lookup=secrets.token_hex(32),
                hint="+91 •••• 0000",
                wards=f"{b},{a}",
                language="en",
                test=True,
                consent_at=t0 - timedelta(days=1),
                created_at=t0 - timedelta(days=1),
            )
        )

    delivered = []

    def fake_deliver(alert_id, at):  # what the delivery service would log
        delivered.append((alert_id, at))
        seq = max(m.sequence for m in engine.messages(db_engine.connect(), alert_id))
        with session_factory.begin() as session:
            for channel, sub in (("cap", None), ("sms", made["subscriber"])):
                session.add(
                    Delivery(
                        alert_id=alert_id,
                        sequence=seq,
                        message_type="alert",
                        channel=channel,
                        subscriber_id=sub,
                        language="en",
                        status="sent",
                        attempts=1,
                        created_at=at,
                        sent_at=at,
                    )
                )
        return {"cap sent": 1, "sms sent": 1}

    clock = Clock(t0 + timedelta(minutes=10))
    client = TestClient(
        create_app(clock, private=private, deliver=fake_deliver, hosts=["testserver"])
    )

    # The page loads; anything else needs a login; a POST needs the console header.
    assert client.get("/").status_code == 200
    assert "default-src 'self'" in client.get("/").headers["content-security-policy"]
    assert client.get("/api/overview").status_code == 401
    step = operators.step_of(datetime.now(UTC))  # later codes are counted from this step
    login = {"name": made["operator"], "password": PASSWORD, "code": code(secret, step)}
    assert client.post("/api/login", json=login).status_code == 403  # no header
    other = TestClient(client.app, base_url="http://evil.example")
    assert other.get("/").status_code == 400  # a page on another host name cannot reach it

    # Both factors.
    bad = client.post("/api/login", json=login | {"code": "000000"}, headers=H)
    assert bad.status_code == 401
    ok = client.post("/api/login", json=login, headers=H)
    assert ok.status_code == 200, ok.text
    assert "httponly" in ok.headers["set-cookie"].lower()
    assert "samesite=strict" in ok.headers["set-cookie"].lower()

    view = client.get("/api/overview").json()
    assert view["clock"]["simulated"] and not view["clock"]["live"]
    waiting = {w["id"]: w for w in view["waiting"]}
    assert waiting[red_draft]["reasons"] == ["red alert"] and waiting[red_draft]["ward_id"] == b
    assert [x["alert_id"] for x in view["active"]] == [orange_alert]

    # Approve within five minutes of logging in: no second code needed.
    sent = client.post("/api/approve", json={"message_ids": [red_draft]}, headers=H).json()
    assert sent["results"][0]["ok"] and sent["results"][0]["alert_id"] == red_alert
    assert sent["delivery"][red_alert] == {"cap sent": 1, "sms sent": 1}
    assert delivered and delivered[0][0] == red_alert
    again = client.post("/api/approve", json={"message_ids": [red_draft]}, headers=H).json()
    assert not again["results"][0]["ok"]  # already sent

    view = client.get("/api/overview").json()
    red = next(x for x in view["active"] if x["alert_id"] == red_alert)
    assert red["severity"] == "red" and red["approved_by"] == made["operator"]
    assert red["reach"]["cap_feed"] and red["reach"]["reached"] == 1
    assert red["reach"]["subscribers"] == 1 and red["reach"]["share"] == 1.0
    orange = next(x for x in view["active"] if x["alert_id"] == orange_alert)
    assert orange["reach"]["reached"] == 0 and orange["reach"]["subscribers"] == 1

    # Unsubscribing after the delivery: still reached, and still one who could get it.
    with db_engine.begin() as conn:
        conn.execute(
            text("UPDATE subscribers SET active = false WHERE id = :s"), {"s": made["subscriber"]}
        )
    red = next(
        x for x in client.get("/api/overview").json()["active"] if x["alert_id"] == red_alert
    )
    assert (red["reach"]["reached"], red["reach"]["subscribers"]) == (1, 1)
    assert red["reach"]["channels"]["sms"] == {
        "subscribers": 1,
        "reached": 1,
        "failed": 0,
        "skipped": 0,
    }
    with db_engine.begin() as conn:
        conn.execute(
            text("UPDATE subscribers SET active = true WHERE id = :s"), {"s": made["subscriber"]}
        )

    # Ten minutes later the login is no longer fresh: cancelling needs a new code.
    with db_engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE operator_sessions SET verified_at = verified_at - interval '10 minutes' "
                "WHERE operator = :n"
            ),
            {"n": made["operator"]},
        )
    body = {"alert_id": red_alert, "reason": "False alarm: no flooding seen"}
    refused = client.post("/api/cancel", json=body, headers=H)
    assert refused.status_code == 403 and "fresh" in refused.json()["detail"]
    reused = client.post("/api/cancel", json=body | {"code": code(secret, step)}, headers=H)
    assert reused.status_code == 403  # the login code works once
    done = client.post("/api/cancel", json=body | {"code": code(secret, step + 1)}, headers=H)
    assert done.status_code == 200, done.text
    assert done.json()["sequence"] == 2

    view = client.get("/api/overview").json()
    assert red_alert not in [x["alert_id"] for x in view["active"]]
    recent = {r["alert_id"]: r for r in view["false_alarms"]["recent"]}
    assert recent[red_alert]["state"] == "cancelled"
    assert recent[red_alert]["outcome"] == "false alarm (operator)"
    assert recent[red_alert]["cancelled_by"] == made["operator"]
    assert view["false_alarms"]["by_outcome"]["false alarm (operator)"] >= 1
    detail = client.get(f"/api/alerts/{red_alert}").json()
    assert [m["message_type"] for m in detail["messages"]] == ["alert", "cancel"]
    public = keys.public_raw(private)
    import base64

    assert all(keys.verify(base64.b64encode(public).decode(), m) for m in detail["messages"])

    # A newer run raises ward a to red: the update waits; the operator rejects it.
    run2 = f"test-console-{made['tag']}-2"
    save_run(db, run2, {a: Severity.RED, b: Severity.GREEN}, t0 + timedelta(minutes=20), day)
    out = engine.process_run(run2, now=t0 + timedelta(minutes=20), private=private)
    (update_draft, *_), = out["pending"]  # fmt: skip
    clock._offset += timedelta(minutes=15)  # the drill clock moves past the new run
    short = client.post(
        "/api/reject", json={"message_ids": [update_draft], "reason": "x"}, headers=H
    )
    assert short.status_code == 422  # a reason is needed
    rej = client.post(
        "/api/reject",
        json={"message_ids": [update_draft], "reason": "models disagree; wait"},
        headers=H,
    ).json()
    assert rej["results"] == [{"message_id": update_draft, "ok": True}]

    log = client.get("/api/overview").json()["log"]
    mine = [(r["action"], r["ok"]) for r in log if r["operator"] == made["operator"]]
    for entry in [
        ("login", False),
        ("login", True),
        ("approve", True),
        ("approve", False),
        ("confirm", False),
        ("cancel", True),
        ("reject", True),
    ]:
        assert entry in mine, entry
    assert all(r["acting_as"] for r in log if r["operator"] == made["operator"] and
               r["action"] in ("approve", "cancel", "reject"))  # fmt: skip

    # Log out: the cookie no longer works.
    assert client.post("/api/logout", headers=H).status_code == 200
    assert client.get("/api/overview").status_code == 401

    # A session idle for longer than the limit ends.
    from api.db import OperatorSession

    now = datetime.now(UTC)
    with session_factory.begin() as session:
        session.add(
            OperatorSession(
                token_hash=auth._hash("idle-token"),
                operator=made["operator"],
                created_at=now - timedelta(minutes=30),
                last_seen=now - auth.IDLE - timedelta(seconds=1),
                verified_at=now - timedelta(minutes=30),
            )
        )
    with session_factory.begin() as session:
        assert auth.find(session, "idle-token", now) is None
        assert session.get(OperatorSession, auth._hash("idle-token")).ended_at == now


def test_session_freshness():
    from api.db import OperatorSession

    now = datetime(2026, 1, 1, tzinfo=UTC)
    row = OperatorSession(verified_at=now - timedelta(minutes=4))
    assert auth.fresh(row, now)
    row.verified_at = now - auth.FRESH - timedelta(seconds=1)
    assert not auth.fresh(row, now)

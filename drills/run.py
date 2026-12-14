"""Running a drill (Stage 40): a TEST alert for a ward, approved by the drill operator, delivered
to the phones, then watched for receipts, answers and SMS fallbacks.

Every drill message is stored TEST, whatever ALERTS_LIVE says, with run id drill-<time>: the
engine's forecast runs never treat it as the ward's alert (alerts/engine.py active_alerts), and
the drill operator can act on nothing else. Each step goes through the real approve_as.
"""

import time
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import text
from sqlalchemy.orm import Session

from alerts import engine, keys, operators
from api.db import SessionLocal, init_db
from api.schemas import Alert, Hazard, MessageType, Severity, Trust
from console import auth
from delivery import subscribers as subs
from drills import operator

LEVELS = ("orange", "red")
HAZARDS = ("flood", "heat")


def _log(session: Session, now: datetime, action: str, ok: bool, target: str, detail: str):
    auth.log(session, now, operator.NAME, action, ok, target, detail)


def _signed_in(session: Session, now: datetime):
    creds = operator.ensure(session, now)
    try:
        return operator.login(session, creds, now)
    except operators.LoginError as exc:
        _log(session, now, "login", False, "drill", str(exc))
        session.commit()
        raise


def _approve(session: Session, message_id: int, now: datetime, private) -> Alert:
    """Approve a draft stored in this session; the caller signed in first, so a refused login
    never leaves a draft behind. A refused approval drops the draft and logs the refusal."""
    try:
        alert = engine.approve_as(session, message_id, operator.NAME, now, private)
    except ValueError as exc:
        session.rollback()
        _log(session, now, "approve", False, str(message_id), str(exc))
        session.commit()
        raise
    _log(
        session,
        now,
        "approve",
        True,
        str(message_id),
        f"drill {alert.message_type.value} {alert.alert_id} #{alert.sequence}",
    )
    return alert


def _keys(private: Ed25519PrivateKey | None) -> Ed25519PrivateKey:
    private = private or keys.load()
    keys.register(private)
    return private


def start(
    ward: str,
    hazard: str = "flood",
    level: str = "orange",
    minutes: int = 60,
    now: datetime | None = None,
    private=None,
) -> Alert:
    if level not in LEVELS or hazard not in HAZARDS:
        raise ValueError(f"a drill is {'/'.join(LEVELS)} {'/'.join(HAZARDS)}")
    ward = subs.check_wards([ward])[0]
    init_db()
    private, now = _keys(private), (now or datetime.now(UTC)).replace(microsecond=0)
    sev, haz = Severity(level), Hazard(hazard)
    draft = engine.Draft(
        ward_id=ward,
        hazard=haz,
        message_type=MessageType.ALERT,
        severity=sev,
        trust=Trust.HIGH,
        action_code=engine.ACTION[(haz, sev)],
        onset=now,
        expires_at=now + timedelta(minutes=minutes),
        run_id=f"{engine.DRILL_RUN_PREFIX}{now:%Y%m%dT%H%M%S}",
        reasons=["drill: approved by the drill operator"],
    )
    with SessionLocal() as session:
        _signed_in(session, now)
        row = engine.store(session, draft, is_test=True, now=now)
        alert = _approve(session, row.id, now, private)
        session.commit()
    return alert


def update(alert_id: str, level: str, now: datetime | None = None, private=None) -> Alert:
    if level not in LEVELS:
        raise ValueError(f"a drill level is {' or '.join(LEVELS)}")
    init_db()
    private, now = _keys(private), (now or datetime.now(UTC)).replace(microsecond=0)
    with SessionLocal() as session:
        current = engine.latest_issued(session, alert_id)
        if not engine.is_active(current, now):
            raise ValueError(f"drill {alert_id} is not active")
        haz, sev = Hazard(current.hazard), Severity(level)
        draft = engine.Draft(
            ward_id=current.ward_id,
            hazard=haz,
            message_type=MessageType.UPDATE,
            severity=sev,
            trust=Trust(current.trust),
            action_code=engine.ACTION[(haz, sev)],
            onset=current.onset,
            expires_at=current.expires_at,
            run_id=current.run_id,
            alert_id=alert_id,
            reasons=["drill: approved by the drill operator"],
        )
        _signed_in(session, now)
        row = engine.store(session, draft, is_test=True, now=now)
        alert = _approve(session, row.id, now, private)
        session.commit()
    return alert


def cancel(
    alert_id: str, reason: str = "drill ended", now: datetime | None = None, private=None
) -> Alert:
    init_db()
    private, now = _keys(private), (now or datetime.now(UTC)).replace(microsecond=0)
    with SessionLocal() as session:
        _signed_in(session, now)
        try:
            alert = engine.cancel_as(session, alert_id, operator.NAME, reason, now, private)
        except ValueError as exc:
            _log(session, now, "cancel", False, alert_id, str(exc))
            session.commit()
            raise
        _log(session, now, "cancel", True, alert_id, f"#{alert.sequence}: {reason}")
        session.commit()
    return alert


def deliver(alert_id: str, now: datetime | None = None) -> Counter:
    """The delivery service for this alert: CAP, the region's Firebase topic, subscribers, then
    the SMS fallback pass."""
    from delivery.send import Service

    return Service().run(now, alert_id)


def progress(alert_id: str) -> dict:
    with SessionLocal() as session:
        row = (
            session.execute(
                text(
                    "SELECT (SELECT count(DISTINCT device_id) FROM delivery_receipts"
                    " WHERE alert_id = :a) AS phones,"
                    " (SELECT count(*) FROM alert_status WHERE alert_id = :a) AS answers,"
                    " (SELECT count(*) FROM sms_outbox WHERE alert_id = :a) AS texts,"
                    " (SELECT count(*) FROM sms_outbox WHERE alert_id = :a AND status = 'sent')"
                    " AS texts_sent"
                ),
                {"a": alert_id},
            )
            .mappings()
            .one()
        )
    return dict(row)


def watch(
    alert_id: str,
    minutes: float,
    every: float = 15,
    out: Callable = print,
    sleep: Callable = time.sleep,
) -> dict:
    """Run delivery and the fallback pass every `every` seconds for `minutes`, printing changes."""
    end, last = time.monotonic() + minutes * 60, None
    while True:
        counts = deliver(alert_id)
        now = progress(alert_id)
        if counts or now != last:
            sent = ", ".join(f"{c} {s} {n}" for (c, s), n in sorted(counts.items())) or "-"
            out(
                f"{datetime.now(UTC):%H:%M:%S} delivered: {sent} | phones confirmed "
                f"{now['phones']}, answers {now['answers']}, texts {now['texts_sent']}/"
                f"{now['texts']} sent"
            )
            last = now
        if time.monotonic() >= end:
            return now
        sleep(every)

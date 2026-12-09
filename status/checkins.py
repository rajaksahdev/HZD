"""Check-ins from the app (Stage 40): receipts and "safe / need help" after an alert.

Opt-in. A phone that turns on check-ins registers its wards (those of its own cell, from the
signed route pack: Stage 38) and gets a device id and a random secret; the server keeps only the
secret's SHA-256. With the secret the app then sends:
- a receipt for each alert message it accepted (after its own signature check), which is what
  the SMS fallback waits for (delivery/fallback.py);
- "safe" or "help" for an alert of its wards. A help may carry the phone's H3 cell (res 8,
  about 0.7 km2) so operators know roughly where; a safe never does.
Optionally the phone gives a mobile number: it becomes an SMS subscriber that is texted only if
the app does not confirm an orange or red alert in time. The number is sealed like every
contact (Stage 18): the API can store it but not read it back.

This module uses public material only; the API calls it.
"""

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta

import h3
from sqlalchemy import text
from sqlalchemy.orm import Session

from alerts import render
from api.db import Subscriber
from delivery import subscribers as subs

STATUS_WINDOW = timedelta(hours=6)  # answers count until this long after the alert expired
MAX_STATUS_PER_HOUR = 20  # per device


class Refused(ValueError):
    """A check-in the service will not store; the message says why."""


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def register(
    session: Session,
    wards: list[str],
    language: str,
    consent: bool,
    test: bool,
    now: datetime,
    sms_number: str | None = None,
) -> dict:
    if not consent:
        raise Refused("consent: the person must agree to check-ins")
    if language not in render.LANGUAGES:
        raise Refused("a language: en, hi or mr")
    try:
        wards = subs.check_wards(wards)
    except subs.Refused as exc:
        raise Refused(str(exc)) from exc
    device_id, secret = secrets.token_hex(8), secrets.token_urlsafe(32)
    session.execute(
        text(
            "INSERT INTO app_devices (device_id, secret_hash, wards, language, test, consent_at, "
            "created_at, active) VALUES (:d, :h, :w, :l, :t, :n, :n, true)"
        ),
        {
            "d": device_id,
            "h": _hash(secret),
            "w": ",".join(wards),
            "l": language,
            "t": test,
            "n": now,
        },
    )
    hint = None
    if sms_number:
        try:
            sub = subs.subscribe(
                session, "sms", {"number": sms_number}, wards, language, consent, test=test, now=now
            )
        except subs.Refused as exc:
            raise Refused(str(exc)) from exc
        sub.fallback_for, hint = device_id, sub.hint
        session.flush()
    return {
        "device_id": device_id,
        "secret": secret,
        "wards": wards,
        "lang": language,
        "test": test,
        "sms_fallback": hint,
    }


def device(session: Session, device_id: str, secret: str) -> dict:
    row = (
        session.execute(
            text("SELECT * FROM app_devices WHERE device_id = :d AND active"), {"d": device_id}
        )
        .mappings()
        .first()
    )
    # Compare even when there is no such device, so timing does not tell ids apart.
    stored = row["secret_hash"] if row else "0" * 64
    if not hmac.compare_digest(stored, _hash(secret)) or row is None:
        raise Refused("a registered device and its secret")
    return dict(row)


def unregister(session: Session, device_id: str, secret: str) -> bool:
    d = device(session, device_id, secret)
    session.execute(
        text("UPDATE app_devices SET active = false WHERE device_id = :d"), {"d": d["device_id"]}
    )
    for sub in session.query(Subscriber).filter(Subscriber.fallback_for == d["device_id"]):
        subs.end(sub, "app check-ins turned off")
    return True


def _message(session: Session, alert_id: str, sequence: int | None = None) -> dict | None:
    q = (
        "SELECT alert_id, sequence, ward_id, is_test, expires_at, issued_at, message_type "
        "FROM alert_messages WHERE alert_id = :a AND status = 'issued'"
    )
    q += " AND sequence = :s" if sequence is not None else " ORDER BY sequence DESC LIMIT 1"
    row = session.execute(text(q), {"a": alert_id, "s": sequence}).mappings().first()
    return dict(row) if row else None


def receipt(
    session: Session,
    device_id: str,
    secret: str,
    alert_id: str,
    sequence: int,
    via: str,
    now: datetime,
) -> bool:
    """True when newly stored; False when this phone had already confirmed this message."""
    d = device(session, device_id, secret)
    if via not in ("push", "pull"):
        raise Refused("via: push or pull")
    m = _message(session, alert_id, sequence)
    if m is None:
        raise Refused("an issued alert message")
    if m["ward_id"] not in d["wards"].split(","):
        raise Refused("an alert for this phone's wards")
    done = session.execute(
        text(
            "INSERT INTO delivery_receipts (alert_id, sequence, device_id, received_at, via) "
            "VALUES (:a, :s, :d, :n, :v) ON CONFLICT DO NOTHING"
        ),
        {"a": alert_id, "s": sequence, "d": d["device_id"], "n": now, "v": via},
    )
    return done.rowcount == 1


def app_status(
    session: Session,
    device_id: str,
    secret: str,
    alert_id: str,
    status: str,
    now: datetime,
    cell: str | None = None,
) -> dict:
    d = device(session, device_id, secret)
    if status not in ("safe", "help"):
        raise Refused("a status: safe or help")
    m = _message(session, alert_id)
    if m is None:
        raise Refused("an issued alert")
    if m["ward_id"] not in d["wards"].split(","):
        raise Refused("an alert for this phone's wards")
    if m["is_test"] != d["test"]:
        raise Refused("an alert of the kind this phone takes (TEST or live)")
    if m["expires_at"] + STATUS_WINDOW < now:
        raise Refused("an alert still in force or ended in the last 6 hours")
    recent = session.execute(
        text("SELECT count(*) FROM alert_status WHERE device_id = :d AND received_at > :t"),
        {"d": d["device_id"], "t": now - timedelta(hours=1)},
    ).scalar()
    if recent >= MAX_STATUS_PER_HOUR:
        raise Refused(f"at most {MAX_STATUS_PER_HOUR} answers an hour")
    if cell is not None and status == "help":
        if not (h3.is_valid_cell(cell) and h3.get_resolution(cell) == 8):
            raise Refused("an H3 cell at resolution 8")
    else:
        cell = None  # a "safe" never says where the phone is
    backup = (
        session.query(Subscriber)
        .filter(Subscriber.fallback_for == d["device_id"], Subscriber.active.is_(True))
        .first()
    )  # the phone's own SMS number, sealed, so an operator can call back
    row = session.execute(
        text(
            "INSERT INTO alert_status (alert_id, ward_id, status, source, device_id, "
            "subscriber_id, sealed, hint, cell, is_test, received_at) VALUES (:a, :w, :s, 'app', "
            ":d, :sub, :sealed, :hint, :c, :t, :n) RETURNING id"
        ),
        {
            "a": alert_id,
            "w": m["ward_id"],
            "s": status,
            "d": d["device_id"],
            "sub": backup.id if backup else None,
            "sealed": backup.sealed if backup else None,
            "hint": backup.hint if backup else "app",
            "c": cell,
            "t": m["is_test"],
            "n": now,
        },
    ).scalar()
    return {"status_id": row, "alert_id": alert_id, "ward_id": m["ward_id"], "status": status}

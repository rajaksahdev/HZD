"""Texts received by the gateway phone (Stage 40): a reply to an alert, stored and answered.

Each text is stored once (sms_inbox) with the number sealed and only a keyed hash in clear
(as subscribers are, Stage 18). It is read with status/replies.py and, if it is safe or help:
- from a subscriber: linked to the latest alert for one of their wards (still in force, or ended
  in the last 6 hours, TEST or live as they take them), and they get a short confirmation;
- from an unknown number, or with no alert to link to: kept as an unlinked answer that operators
  still see, never answered (the gateway texts only people who subscribed).
A text that is not understood gets one "reply SAFE or HELP" if it came from a subscriber.
Replies are queued for the gateway (delivery/outbox.py) and count against the daily cap.
"""

from datetime import datetime

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from api.db import Subscriber
from delivery import outbox, seal
from delivery import subscribers as subs
from delivery.channels import mask_phone
from status import replies
from status.checkins import STATUS_WINDOW


def _number(raw: str) -> str:
    try:
        return subs.normalise_phone(raw)
    except subs.Refused:
        return "".join(c for c in raw if c.isdigit() or c == "+")[:20] or "unknown"


def latest_alert(session: Session, wards: list[str], test: bool, now: datetime) -> dict | None:
    row = (
        session.execute(
            text(
                "SELECT DISTINCT ON (alert_id) alert_id, ward_id, is_test, issued_at, expires_at "
                "FROM alert_messages WHERE status = 'issued' AND ward_id = ANY(:w) "
                "AND issued_at <= :n AND (is_test OR NOT :t) ORDER BY alert_id, sequence DESC"
            ),
            {"w": wards, "t": test, "n": now},
        )
        .mappings()
        .all()
    )
    live = [dict(r) for r in row if r["expires_at"] + STATUS_WINDOW >= now]
    return max(live, key=lambda r: r["issued_at"]) if live else None


def receive(
    session: Session,
    raw_number: str,
    body: str,
    received_at: datetime,
    public_key: str,
    pepper: str,
    now: datetime,
) -> dict:
    number = _number(raw_number)
    lookup = seal.lookup(pepper, "sms", number)
    body = body.strip()[:400]
    seen = (
        session.execute(
            text(
                "SELECT id, verdict, alert_id, status_id FROM sms_inbox WHERE lookup = :l "
                "AND received_at = :r AND body = :b"
            ),
            {"l": lookup, "r": received_at, "b": body},
        )
        .mappings()
        .first()
    )
    if seen:
        return {
            "inbox_id": seen["id"],
            "verdict": seen["verdict"],
            "alert_id": seen["alert_id"],
            "status_id": seen["status_id"],
            "duplicate": True,
        }
    sealed, hint = seal.seal(public_key, {"number": number}), mask_phone(number)
    verdict = replies.parse(body)
    sub = session.scalars(
        select(Subscriber).where(Subscriber.lookup == lookup, Subscriber.active.is_(True))
    ).first()
    alert = latest_alert(session, sub.wards.split(","), sub.test, now) if sub else None
    status_id = None
    if verdict:
        status_id = session.execute(
            text(
                "INSERT INTO alert_status (alert_id, ward_id, status, source, subscriber_id, "
                "sealed, hint, is_test, received_at) VALUES (:a, :w, :s, 'sms', :sub, :sealed, "
                ":h, :t, :n) RETURNING id"
            ),
            {
                "a": alert["alert_id"] if alert else None,
                "w": alert["ward_id"] if alert else None,
                "s": verdict,
                "sub": sub.id if sub else None,
                "sealed": sealed,
                "h": hint,
                "t": alert["is_test"] if alert else True,
                "n": received_at,
            },
        ).scalar()
    inbox_id = session.execute(
        text(
            "INSERT INTO sms_inbox (lookup, sealed, hint, body, received_at, stored_at, verdict, "
            "alert_id, status_id) VALUES (:l, :sealed, :h, :b, :r, :n, :v, :a, :s) RETURNING id"
        ),
        {
            "l": lookup,
            "sealed": sealed,
            "h": hint,
            "b": body,
            "r": received_at,
            "n": now,
            "v": verdict or "unknown",
            "a": alert["alert_id"] if alert else None,
            "s": status_id,
        },
    ).scalar()
    answered = None
    if sub is not None:
        is_test = alert["is_test"] if alert else sub.test
        try:
            answered = outbox.queue(
                session,
                "reply",
                sub.sealed,
                sub.hint,
                replies.reply_for(verdict, sub.language, is_test),
                is_test,
                now,
                alert["alert_id"] if alert else None,
                subscriber_id=sub.id,
            )
        except (outbox.CapReached, outbox.NotLive) as exc:
            answered = f"not answered: {exc}"
    return {
        "inbox_id": inbox_id,
        "verdict": verdict or "unknown",
        "alert_id": alert["alert_id"] if alert else None,
        "status_id": status_id,
        "subscriber": sub.id if sub else None,
        "reply": answered,
        "duplicate": False,
    }

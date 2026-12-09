"""SMS fallback (Stage 40): text the people whose app did not confirm an alert in time.

A phone that turned on check-ins with a mobile number has an SMS subscriber linked to it
(subscribers.fallback_for). After each delivery run this pass looks at every orange or red alert
message still in force:
- if the linked phone has not sent a receipt for it (or a later message of the same alert)
  within the delay, 3 minutes for red and 10 for orange, the number gets the alert by SMS;
- each subscriber gets each message at most once (logged as channel 'sms_fallback'), retried up
  to 3 times on failure, never past the daily SMS cap (delivery/outbox.py);
- a cancel goes by SMS at once, but only to those who got the alert itself by SMS.
TEST alerts go only to subscribers who take TEST alerts; yellow and green never alert at all.
"""

import json
from datetime import datetime, timedelta

from sqlalchemy import text
from sqlalchemy.orm import Session

from api.db import Delivery
from api.schemas import Alert, MessageType
from delivery import subscribers as subs

CHANNEL = "sms_fallback"
DELAY = {"red": timedelta(minutes=3), "orange": timedelta(minutes=10)}
MAX_ATTEMPTS = 3


def confirmed(session: Session, alert_id: str, sequence: int, device_id: str) -> bool:
    """The phone confirmed this message, or a later one of the same alert."""
    return bool(
        session.execute(
            text(
                "SELECT 1 FROM delivery_receipts WHERE alert_id = :a AND sequence >= :s "
                "AND device_id = :d LIMIT 1"
            ),
            {"a": alert_id, "s": sequence, "d": device_id},
        ).first()
    )


def texted_alert(session: Session, alert_id: str, subscriber_id: str) -> bool:
    return bool(
        session.execute(
            text(
                "SELECT 1 FROM deliveries WHERE alert_id = :a AND subscriber_id = :s "
                "AND channel = :c AND status = 'sent' AND message_type <> 'cancel' LIMIT 1"
            ),
            {"a": alert_id, "s": subscriber_id, "c": CHANNEL},
        ).first()
    )


def run(session: Session, now: datetime, sms, alert_id: str | None = None) -> list[Delivery]:
    """One pass. `sms`: the SMS channel (the gateway, or the simulation in tests and demos)."""
    from delivery.send import _log, _record, _text, due

    done = []
    for message in due(session, now, alert_id):
        alert = Alert(**json.loads(message.body))
        cancel = alert.message_type == MessageType.CANCEL
        delay = DELAY.get(alert.severity.value)
        if delay is None:
            continue
        backups = [
            s
            for s in subs.for_ward(session, alert.ward_id)
            if s.channel == "sms" and s.fallback_for
        ]
        for sub in backups:
            if alert.is_test and not sub.test:
                continue
            if cancel:
                if not texted_alert(session, alert.alert_id, sub.id):
                    continue
            elif now - alert.issued_at < delay or confirmed(
                session, alert.alert_id, alert.sequence, sub.fallback_for
            ):
                continue
            row = _log(session, alert, CHANNEL, sub.id, sub.language)
            if row.status in ("sent", "skipped") or row.attempts >= MAX_ATTEMPTS:
                continue
            text_, _ = _text(alert, sub.language)
            row.language = text_.language
            if getattr(sms, "needs_session", False):
                result = sms.send(
                    {},
                    alert,
                    text_,
                    int((alert.expires_at - now).total_seconds()),
                    session=session,
                    subscriber=sub,
                    purpose="fallback",
                    now=now,
                )
            else:  # the simulation writes the masked number only
                result = sms.send({"number": sub.hint}, alert, text_, 0)
            _record(row, result, now)
            done.append(row)
    session.flush()
    return done

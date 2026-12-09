"""The queue of texts for the gateway phone (Stage 40), with its daily cap.

The gateway is an ordinary SIM (docs/status.md): Indian rules allow about 100 texts a day from
one, so everything it sends (alert fallbacks and replies) counts against SMS_DAILY_CAP (default
80) over the last 24 hours. Past the cap nothing more is queued and the caller logs why.
Numbers are stored sealed; only the SMS bridge opens them, as the phone takes each text.
"""

import os
from datetime import datetime, timedelta

from sqlalchemy import text
from sqlalchemy.orm import Session

from alerts import engine

DEFAULT_CAP = 80


class CapReached(Exception):
    pass


class NotLive(Exception):
    pass


def daily_cap() -> int:
    try:
        return max(0, int(os.getenv("SMS_DAILY_CAP", DEFAULT_CAP)))
    except ValueError:
        return DEFAULT_CAP


def sent_last_day(session: Session, now: datetime) -> int:
    return session.execute(
        text("SELECT count(*) FROM sms_outbox WHERE created_at > :t AND status <> 'failed'"),
        {"t": now - timedelta(days=1)},
    ).scalar()


def queue(
    session: Session,
    purpose: str,
    sealed: str,
    hint: str,
    body: str,
    is_test: bool,
    now: datetime,
    alert_id: str | None = None,
    sequence: int | None = None,
    subscriber_id: str | None = None,
) -> int:
    """Queue one text; return its id. Refuses past the daily cap, and a non-TEST text unless the
    service is live (ALERTS_LIVE=1)."""
    if not is_test and not engine.live():
        raise NotLive("a live text while the service is not live")
    session.execute(text("SELECT pg_advisory_xact_lock(726040)"))  # one cap check at a time
    cap = daily_cap()
    if sent_last_day(session, now) >= cap:
        raise CapReached(f"daily SMS cap reached ({cap} in 24 h)")
    return session.execute(
        text(
            "INSERT INTO sms_outbox (purpose, alert_id, sequence, subscriber_id, sealed, hint, "
            "body, is_test, status, created_at) VALUES (:p, :a, :s, :sub, :sealed, :h, :b, :t, "
            "'queued', :n) RETURNING id"
        ),
        {
            "p": purpose,
            "a": alert_id,
            "s": sequence,
            "sub": subscriber_id,
            "sealed": sealed,
            "h": hint,
            "b": body,
            "t": is_test,
            "n": now,
        },
    ).scalar()

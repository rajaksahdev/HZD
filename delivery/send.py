"""The delivery service (Stage 18): every issued alert message to the CAP feed and to every
subscriber of its ward, each delivery logged by channel.

Rules:
- Each message goes out once per subscriber and channel (a unique index enforces it); a
  failed delivery is retried on the next run, up to 3 attempts.
- Messages go in sequence order, so an update never arrives before its alert.
- Expired messages are not sent. TEST messages go only to subscribers who accept TEST alerts.
- At most 10 messages an hour per subscriber; cancels are never held back.
- The text is rendered in the subscriber's language (Stage 16). A live message in a language no
  native speaker has signed off goes out in English instead, and the log says so.
- A push subscription the browser has dropped (404 or 410) is ended.
- Stage 40: an SMS subscriber that backs up an app device (fallback_for) is not texted here; the
  fallback pass after the deliveries texts it only if that phone has not confirmed an orange or
  red alert in time (delivery/fallback.py). SMS_CHANNEL=gateway sends real texts through the
  gateway phone (delivery/sms_bridge.py); the default is the simulation.

This process reads the private keys in secrets/ (contact and VAPID); the API never does.

python -m delivery.send                 # every message not yet delivered
python -m delivery.send --alert ID      # one alert
python -m delivery.send --at 2025-10-22T18:30+05:30   # as at a time, for a hindcast
python -m delivery.send --report        # deliveries by channel and status
"""

import argparse
import json
import sys
from collections import Counter
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from alerts import render
from api.db import AlertMessage, Delivery, SessionLocal, init_db
from api.schemas import Alert, MessageType
from delivery import keys, seal
from delivery import subscribers as subs
from delivery.channels import CapFeed, FcmPush, Result, WebPush, sms_channel, topic_for

MAX_ATTEMPTS = 3
PER_HOUR = 10


def due(session: Session, now: datetime, alert_id: str | None = None) -> list[AlertMessage]:
    """Issued messages still in force at `now`: an expired one is history, not news."""
    q = select(AlertMessage).where(
        AlertMessage.status == "issued",
        AlertMessage.issued_at <= now,
        AlertMessage.expires_at > now,
        AlertMessage.body.is_not(None),
    )
    if alert_id:
        q = q.where(AlertMessage.alert_id == alert_id)
    return list(
        session.scalars(
            q.order_by(AlertMessage.issued_at, AlertMessage.alert_id, AlertMessage.sequence)
        )
    )


def _log(
    session: Session, alert: Alert, channel: str, subscriber: str | None, lang: str
) -> Delivery:
    row = session.scalars(
        select(Delivery).where(
            Delivery.alert_id == alert.alert_id,
            Delivery.sequence == alert.sequence,
            Delivery.channel == channel,
            Delivery.subscriber_id.is_(None)
            if subscriber is None
            else Delivery.subscriber_id == subscriber,
        )
    ).first()
    if row is None:
        row = Delivery(
            alert_id=alert.alert_id,
            sequence=alert.sequence,
            message_type=alert.message_type.value,
            channel=channel,
            subscriber_id=subscriber,
            language=lang,
            status="new",
            attempts=0,
            created_at=datetime.now(UTC),
        )
        session.add(row)
    return row


def _record(row: Delivery, result: Result, now: datetime) -> None:
    row.status, row.reason, row.detail = result.status, result.reason, result.detail
    if result.status != "skipped":
        row.attempts += 1
    if result.status == "sent":
        row.sent_at = now


def _sent_last_hour(session: Session, subscriber: str, now: datetime) -> int:
    return (
        session.scalar(
            select(func.count(Delivery.id)).where(
                Delivery.subscriber_id == subscriber,
                Delivery.status == "sent",
                Delivery.sent_at > now - timedelta(hours=1),
            )
        )
        or 0
    )


def _text(alert: Alert, language: str):
    try:
        return render.render(alert, language), None
    except render.UnreviewedLanguage:
        return render.render(alert, render.SOURCE), f"{language} not reviewed: sent in English"


def regions_for(session: Session, area_id: str) -> list[str]:
    """Stage 38: the region packs whose area layer has this area (a Mumbai ward -> mumbai)."""
    import regions

    rows = session.execute(
        text("SELECT DISTINCT region_id, layer FROM cell_admin WHERE unit_id = :a"),
        {"a": area_id},
    ).fetchall()
    return sorted(r for r, layer in rows if r in regions.names()
                  and regions.load(r).area_layer == layer)  # fmt: skip


def region_texts(alert: Alert, region: str) -> list:
    """The wording in each of the region's languages the templates have (one per language)."""
    import regions

    out = {}
    for lang in regions.load(region).languages:
        if lang in render.LANGUAGES:
            t, _ = _text(alert, lang)
            out.setdefault(t.language, t)
    return list(out.values()) or [_text(alert, render.SOURCE)[0]]


class Service:
    def __init__(self, sms=None, push=None, cap=None, contact_key=None, fcm=None):
        self.sms = sms or sms_channel()
        self.push = push or WebPush(keys.VAPID_PATH)
        self.fcm = fcm or FcmPush()
        self.cap = cap or CapFeed()
        self.contact_key = contact_key or keys.load_contact()

    def deliver(self, session: Session, message: AlertMessage, now: datetime) -> list[Delivery]:
        alert = Alert(**json.loads(message.body))
        done = []
        expired = alert.expires_at <= now
        ttl = int((alert.expires_at - now).total_seconds())

        feed = _log(session, alert, "cap", None, "all")
        if feed.status not in ("sent", "skipped"):
            _record(feed, self.cap.publish(session.connection(), alert), now)
            done.append(feed)

        # Stage 38: the region broadcast to the app. Every phone of the region gets it and
        # decides itself, from its own cell, whether it is meant (relay/alarm.py); TEST and live
        # go to different topics, so only phones that asked for TEST alerts get TEST ones.
        cast = _log(session, alert, "fcm_topic", None, "all")
        if cast.status not in ("sent", "skipped") and cast.attempts < MAX_ATTEMPTS:
            places = regions_for(session, alert.ward_id)
            if expired:
                result = Result("skipped", "expired before it could be sent")
            elif not places:
                result = Result("skipped", f"no region pack has area {alert.ward_id}")
            else:
                results = [self.fcm.send_topic(topic_for(r, alert.is_test), alert,
                                               region_texts(alert, r), ttl, raw_body=message.body)
                           for r in places]  # fmt: skip
                result = next((x for x in results if x.status == "failed"), None) or next(
                    (x for x in results if x.status == "skipped"), None) or Result(
                    "sent", detail="; ".join(x.detail or "" for x in results)[:200])  # fmt: skip
            _record(cast, result, now)
            done.append(cast)

        for sub in subs.for_ward(session, alert.ward_id):
            channel = {"sms": self.sms, "webpush": self.push, "fcm": self.fcm}.get(sub.channel)
            if channel is None or sub.fallback_for:  # Stage 40: fallbacks wait (fallback.py)
                continue
            row = _log(session, alert, sub.channel, sub.id, sub.language)
            if row.status in ("sent", "skipped") or row.attempts >= MAX_ATTEMPTS:
                continue
            if expired:
                result = Result("skipped", "expired before it could be sent")
            elif alert.is_test and not sub.test:
                result = Result("skipped", "TEST alert; subscriber takes live alerts only")
            elif (
                alert.message_type != MessageType.CANCEL
                and _sent_last_hour(session, sub.id, now) >= PER_HOUR
            ):
                result = Result("skipped", f"rate limit: {PER_HOUR} an hour")
            else:
                text, note = _text(alert, sub.language)
                row.language = text.language
                contact = seal.open_sealed(self.contact_key, sub.sealed)
                if sub.channel == "fcm":  # the phone checks the signed body exactly as issued
                    result = channel.send(contact, alert, text, ttl, raw_body=message.body)
                elif getattr(channel, "needs_session", False):  # Stage 40: the gateway queue
                    result = channel.send(contact, alert, text, ttl, session=session,
                                          subscriber=sub, now=now)  # fmt: skip
                else:
                    result = channel.send(contact, alert, text, ttl)
                if note and result.status == "sent":
                    result.reason = note
                if result.gone:
                    subs.end(sub, result.reason or "contact gone")
            _record(row, result, now)
            done.append(row)
        session.flush()
        return done

    def run(self, now: datetime | None = None, alert_id: str | None = None) -> Counter:
        from delivery import fallback

        now = now or datetime.now(UTC)
        counts = Counter()
        with SessionLocal.begin() as session:
            for message in due(session, now, alert_id):
                for row in self.deliver(session, message, now):
                    counts[(row.channel, row.status)] += 1
            for row in fallback.run(session, now, self.sms, alert_id):
                counts[(row.channel, row.status)] += 1
        return counts


def report(session: Session, alert_id: str | None = None) -> dict:
    q = select(Delivery.channel, Delivery.status, func.count()).group_by(
        Delivery.channel, Delivery.status
    )
    if alert_id:
        q = q.where(Delivery.alert_id == alert_id)
    out: dict = {}
    for channel, status, n in session.execute(q):
        out.setdefault(channel, {})[status] = n
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--alert", metavar="ALERT_ID")
    parser.add_argument("--at", type=lambda s: datetime.fromisoformat(s).astimezone(UTC))
    parser.add_argument("--report", action="store_true")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    init_db()
    if not args.report:
        counts = Service().run(args.at, args.alert)
        if not counts:
            print("Nothing to deliver.")
        for (channel, status), n in sorted(counts.items()):
            print(f"  {channel:8} {status:8} {n}")
    else:
        with SessionLocal() as session:
            for channel, by_status in report(session, args.alert).items():
                print(f"{channel:8} " + ", ".join(f"{s} {n}" for s, n in sorted(by_status.items())))
    return 0


if __name__ == "__main__":
    sys.exit(main())

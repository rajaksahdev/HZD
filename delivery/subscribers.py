"""Subscribers (Stage 18): who gets alerts for which wards, in which language, on which channel.

Contacts are sealed with the public contact key (delivery/seal.py) before they are stored, and
found again by a keyed hash, so the database holds no phone number or push address in clear.
Consent is recorded with its date; after 90 days a subscription lapses and its contact is wiped
(`--purge`, run daily) unless the person subscribes again.

python -m delivery.subscribers --add-sms +919876543210 --wards K-W,L --lang mr --consent
python -m delivery.subscribers --list
python -m delivery.subscribers --remove ID
python -m delivery.subscribers --purge
"""

import argparse
import re
import secrets
import sys
from datetime import UTC, datetime, timedelta
from urllib.parse import urlparse

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from alerts import render
from api.db import DeliveryKey, SessionLocal, Subscriber, init_db
from delivery import keys, seal
from delivery.channels import FCM_TOKEN, mask_phone, push_host_allowed

RETENTION = timedelta(days=90)
CHANNELS = ("sms", "webpush", "fcm")  # fcm: the phone app (Stage 37)
WARDS = tuple(render.wards()["areas"])


class Refused(ValueError):
    """A subscription the service will not store; the message says why."""


def normalise_phone(number: str) -> str:
    digits = re.sub(r"[\s\-()]", "", number)
    if re.fullmatch(r"[6-9]\d{9}", digits):
        digits = "+91" + digits
    if not re.fullmatch(r"\+91[6-9]\d{9}", digits):
        raise Refused("an Indian mobile number: +91 and 10 digits starting 6 to 9")
    return digits


def check_push(subscription: dict) -> dict:
    endpoint = str(subscription.get("endpoint", ""))
    keys_ = subscription.get("keys") or {}
    p256dh, auth = str(keys_.get("p256dh", "")), str(keys_.get("auth", ""))
    if not push_host_allowed(endpoint) or len(endpoint) > 1000:
        raise Refused("a push endpoint from a known browser push service")
    if not re.fullmatch(r"[A-Za-z0-9_-]{80,100}", p256dh) or not re.fullmatch(
        r"[A-Za-z0-9_-]{16,32}", auth
    ):
        raise Refused("the browser's p256dh and auth keys")
    return {"endpoint": endpoint, "keys": {"p256dh": p256dh, "auth": auth}}


def check_wards(wards: list[str]) -> list[str]:
    wanted = [w.strip().upper() for w in wards if w.strip()]
    unknown = [w for w in wanted if w not in WARDS]
    if not wanted or unknown:
        raise Refused(f"ward ids such as K-W or L; unknown: {', '.join(unknown) or 'none given'}")
    return sorted(set(wanted))


def subscribe(
    session: Session,
    channel: str,
    contact: dict,
    wards: list[str],
    language: str,
    consent: bool,
    test: bool = True,
    now: datetime | None = None,
) -> Subscriber:
    """Store or renew a subscription. Uses only public material: the API can call it."""
    if not consent:
        raise Refused("consent: the person must agree to receive alerts")
    if channel not in CHANNELS:
        raise Refused(f"a channel: {', '.join(CHANNELS)}")
    if language not in render.LANGUAGES:
        raise Refused("a language: en, hi or mr")
    wards = check_wards(wards)
    if channel == "sms":
        number = normalise_phone(contact.get("number", ""))
        contact, key, hint = {"number": number}, number, mask_phone(number)
    elif channel == "fcm":
        token = str(contact.get("token", ""))
        if not FCM_TOKEN.fullmatch(token):
            raise Refused("the app's Firebase registration token")
        contact, key, hint = {"token": token}, token, "android app"
    else:
        contact = check_push(contact)
        key, hint = contact["endpoint"], urlparse(contact["endpoint"]).hostname or "?"
    public = session.get(DeliveryKey, "contact")
    if public is None:
        raise Refused("the delivery keys: run python -m delivery.keys --new")
    now = now or datetime.now(UTC)
    lookup = seal.lookup(keys.pepper(), channel, key)
    row = session.scalars(select(Subscriber).where(Subscriber.lookup == lookup)).first()
    if row is None:
        row = Subscriber(id=secrets.token_hex(8), channel=channel, lookup=lookup, created_at=now)
        session.add(row)
    row.sealed = seal.seal(public.public_key, contact)
    row.hint, row.wards, row.language, row.test = hint, ",".join(wards), language, test
    row.consent_at, row.active, row.ended_reason = now, True, None
    session.flush()
    return row


def unsubscribe(session: Session, channel: str, contact_key: str, reason: str = "asked") -> bool:
    lookup = seal.lookup(keys.pepper(), channel, contact_key)
    row = session.scalars(select(Subscriber).where(Subscriber.lookup == lookup)).first()
    if row is None or not row.active:
        return False
    end(row, reason)
    return True


def end(row: Subscriber, reason: str) -> None:
    row.active, row.ended_reason, row.sealed = False, reason[:100], ""


def purge(session: Session, now: datetime | None = None) -> int:
    """End subscriptions whose consent is older than 90 days and wipe their contact."""
    now = now or datetime.now(UTC)
    result = session.execute(
        update(Subscriber)
        .where(Subscriber.consent_at < now - RETENTION, Subscriber.sealed != "")
        .values(active=False, sealed="", ended_reason="consent older than 90 days")
    )
    return result.rowcount


def for_ward(session: Session, ward_id: str) -> list[Subscriber]:
    rows = session.scalars(select(Subscriber).where(Subscriber.active.is_(True)))
    return [r for r in rows if ward_id in r.wards.split(",")]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--add-sms", metavar="NUMBER")
    parser.add_argument("--wards", default="")
    parser.add_argument("--lang", default="en")
    parser.add_argument(
        "--consent", action="store_true", help="the person agreed to receive alerts"
    )
    parser.add_argument(
        "--live", action="store_true", help="also receive live (not only TEST) alerts"
    )
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--remove", metavar="ID")
    parser.add_argument("--purge", action="store_true")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    init_db()
    with SessionLocal.begin() as session:
        if args.add_sms:
            try:
                row = subscribe(
                    session,
                    "sms",
                    {"number": args.add_sms},
                    args.wards.split(","),
                    args.lang,
                    args.consent,
                    test=not args.live,
                )
            except Refused as exc:
                print(f"Not added: needs {exc}")
                return 1
            print(f"subscriber {row.id}: {row.hint}, wards {row.wards}, {row.language}")
        if args.remove:
            row = session.get(Subscriber, args.remove)
            if row is None:
                print(f"no subscriber {args.remove}")
                return 1
            end(row, "removed by an operator")
            print(f"removed {args.remove}")
        if args.purge:
            print(f"{purge(session)} subscriptions past 90 days ended")
        if args.list:
            for r in session.scalars(select(Subscriber).order_by(Subscriber.created_at)):
                state = "active" if r.active else f"ended ({r.ended_reason})"
                print(
                    f"{r.id}  {r.channel:7} {r.hint:24} {r.language}  {r.wards:20} "
                    f"consent {r.consent_at:%Y-%m-%d}  {state}"
                )
    return 0


if __name__ == "__main__":
    sys.exit(main())

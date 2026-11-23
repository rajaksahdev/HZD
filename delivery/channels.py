"""Delivery channels (Stage 18): CAP feed, simulated SMS gateway, web push. Telegram comes later.

Each channel takes one rendered message (Stage 16 AlertText) for one subscriber and returns a
Result for the delivery log. Nothing here decides who gets what: that is delivery/send.py.
"""

import json
import os
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse

from api.config import settings
from api.schemas import Alert, AlertText, MessageType

OUT = settings.data_dir / "delivery"

# Push services the delivery service will POST to. Anything else is refused, so a subscription
# cannot make the server send requests to arbitrary addresses (SSRF).
PUSH_HOSTS = (
    "fcm.googleapis.com",
    "updates.push.services.mozilla.com",
    ".push.services.mozilla.com",
    ".notify.windows.com",
    "web.push.apple.com",
    ".push.apple.com",
)


@dataclass
class Result:
    status: str  # sent, failed, skipped
    reason: str | None = None
    detail: str | None = None
    gone: bool = False  # the contact no longer exists: end the subscription


def push_host_allowed(endpoint: str) -> bool:
    url = urlparse(endpoint)
    host = (url.hostname or "").lower()
    if os.getenv("DELIVERY_ALLOW_LOCAL_PUSH") == "1" and host in ("127.0.0.1", "localhost"):
        return url.scheme in ("http", "https")  # the local stand-in used by the demo and tests
    if url.scheme != "https":
        return False
    return any(host == h or (h.startswith(".") and host.endswith(h)) for h in PUSH_HOSTS)


# --- SMS --------------------------------------------------------------------------------------

GSM7 = set(
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?"
    "¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà"
)
GSM7_EXT = set("^{}\\[~]|€")  # count as two


def sms_encoding(text: str) -> str:
    return "GSM-7" if all(c in GSM7 or c in GSM7_EXT for c in text) else "UCS-2"


def sms_segments(text: str) -> int:
    """Segments a phone network would bill: 160/153 for GSM-7, 70/67 for UCS-2 (Devanagari)."""
    if sms_encoding(text) == "GSM-7":
        units, single, multi = sum(2 if c in GSM7_EXT else 1 for c in text), 160, 153
    else:
        units, single, multi = len(text.encode("utf-16-le")) // 2, 70, 67
    return 1 if units <= single else -(-units // multi)


def _plain(text: str) -> str:
    """SMS-safe punctuation: the middle dot and curly quotes would force UCS-2 in English."""
    for old, new in (("·", "-"), ("’", "'"), ("‘", "'"), ("“", '"'), ("”", '"'), ("…", "...")):
        text = text.replace(old, new)
    return re.sub(r"\s+", " ", text).strip()


def _join(pieces: list[str], language: str) -> str:
    stop = "।" if language == "hi" else "."
    ended = [
        p.strip() if p.strip().endswith((".", "।", "?", "!")) else p.strip() + stop for p in pieces
    ]
    return _plain(" ".join(ended))


def sms_text(text: AlertText, is_test: bool, max_segments: int = 3) -> str:
    """The headline always; then validity, instruction (or its first sentence) and the
    emergency number, each only if the message still fits in `max_segments`."""
    head = ((text.notes[0] + " ") if is_test and text.notes else "") + text.headline
    pieces = [head]
    for extra in (text.until, text.instruction, text.footer[0] if text.footer else None):
        if not extra:
            continue
        options = [extra]
        if extra == text.instruction:
            options.append(re.split(r"(?<=[.।])\s", extra)[0])
        for option in options:
            if sms_segments(_join([*pieces, option], text.language)) <= max_segments:
                pieces.append(option)
                break
    return _join(pieces, text.language)


def mask_phone(number: str) -> str:
    return f"{number[:3]} •••••• {number[-4:]}"


class SimulatedSMS:
    """A stand-in for an SMS provider: what would be handed to it goes to an outbox file, with
    the number masked. Real sending needs a provider account and, in India, DLT-registered
    templates (docs/delivery.md)."""

    name = "sms"

    def __init__(self, outbox: Path | None = None, fail: bool = False):
        self.outbox = outbox or OUT / "sms_outbox.jsonl"
        self.fail = fail  # tests: the provider refuses

    def send(self, contact: dict, alert: Alert, text: AlertText, ttl: int) -> Result:
        body = sms_text(text, alert.is_test)
        if self.fail:
            return Result("failed", "provider refused (simulated)")
        record = {
            "at": datetime.now(UTC).isoformat(timespec="seconds"),
            "to": mask_phone(contact["number"]),
            "alert": f"{alert.alert_id}#{alert.sequence}",
            "language": text.language,
            "encoding": sms_encoding(body),
            "segments": sms_segments(body),
            "text": body,
        }
        self.outbox.parent.mkdir(parents=True, exist_ok=True)
        with open(self.outbox, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
        return Result("sent", detail=f"{record['segments']} {record['encoding']} segment(s)")


# --- Web push ---------------------------------------------------------------------------------


def push_payload(alert: Alert, text: AlertText) -> dict:
    ended = alert.message_type == MessageType.CANCEL
    title = f"{'TEST · ' if alert.is_test else ''}{text.level_label} · {text.place}"
    body = text.headline if ended else f"{text.until}. {text.instruction}"
    return {
        "title": title,
        "body": body,
        "tag": alert.alert_id,  # an update or cancel replaces the earlier notification
        "sequence": alert.sequence,
        "lang": text.language,
        "url": f"/?hazard={alert.hazard.value}&lang={text.language}",
        "test": alert.is_test,
    }


class WebPush:
    """Web push (RFC 8030, encrypted per RFC 8291, VAPID per RFC 8292) through pywebpush."""

    name = "webpush"

    def __init__(self, vapid_key_path: Path, subject: str | None = None):
        self.vapid_key_path = vapid_key_path
        self.subject = subject or os.getenv("VAPID_SUBJECT") or "mailto:alerts@hazardlens.invalid"

    def send(self, contact: dict, alert: Alert, text: AlertText, ttl: int) -> Result:
        from pywebpush import WebPushException, webpush

        endpoint = contact.get("endpoint", "")
        if not push_host_allowed(endpoint):
            return Result("failed", "push service not on the allowed list", gone=True)
        try:
            resp = webpush(
                subscription_info=contact,
                data=json.dumps(push_payload(alert, text), ensure_ascii=False),
                vapid_private_key=str(self.vapid_key_path),
                vapid_claims={"sub": self.subject},
                ttl=max(60, ttl),
                timeout=15,
            )
        except WebPushException as exc:
            status = exc.response.status_code if exc.response is not None else None
            gone = status in (404, 410)
            reason = "subscription expired" if gone else f"push service said {status or exc}"
            return Result("failed", reason[:200], gone=gone)
        except Exception as exc:  # network
            return Result("failed", f"{type(exc).__name__}: {exc}"[:200])
        return Result("sent", detail=f"HTTP {resp.status_code} from {urlparse(endpoint).hostname}")


# --- CAP feed ---------------------------------------------------------------------------------


class CapFeed:
    """Publishes each message as a CAP 1.2 file (Stage 13/16 export) for the public Atom feed
    at /v1/feed/cap.atom, which other alerting systems can poll. One delivery per message."""

    name = "cap"

    def __init__(self, folder: Path | None = None):
        self.folder = folder or OUT / "cap"

    def publish(self, conn, alert: Alert) -> Result:
        from alerts import cap, engine

        xml = engine.cap_xml(conn, alert.alert_id, alert.sequence)
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self.folder / f"{cap.identifier(alert.alert_id, alert.sequence)}.xml"
        path.write_text(xml, "utf-8")
        return Result("sent", detail=path.name)

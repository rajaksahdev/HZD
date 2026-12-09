"""Delivery channels: CAP feed, simulated SMS, web push (Stage 18); Firebase for the app (37).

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


class GatewaySMS:
    """Stage 40: real texts through the gateway phone (android/gateway, its own SIM). The text is
    queued with the subscriber's sealed number (delivery/outbox.py, daily cap); the gateway app
    takes it through the SMS bridge and reports back when the phone has sent it. "sent" here
    means handed to the gateway, as SimulatedSMS means written to its outbox file. Chosen with
    SMS_CHANNEL=gateway in .env; the default stays the simulation."""

    name = "sms"
    needs_session = True

    def send(
        self,
        contact: dict,
        alert: Alert,
        text: AlertText,
        ttl: int,
        session=None,
        subscriber=None,
        purpose: str = "alert",
        now: datetime | None = None,
    ) -> Result:
        from delivery import outbox

        if session is None or subscriber is None:
            return Result("failed", "gateway SMS needs the database session and subscriber")
        body = sms_text(text, alert.is_test)
        try:
            n = outbox.queue(session, purpose, subscriber.sealed, subscriber.hint, body,
                             alert.is_test, now or datetime.now(UTC), alert.alert_id,
                             alert.sequence, subscriber.id)  # fmt: skip
        except (outbox.CapReached, outbox.NotLive) as exc:
            return Result("skipped", str(exc)[:200])
        segments = sms_segments(body)
        return Result("sent", detail=f"queued for the gateway #{n}, {segments} segment(s)")


def sms_channel():
    """The SMS channel .env asks for: SMS_CHANNEL=gateway, else the simulation."""
    return GatewaySMS() if os.getenv("SMS_CHANNEL", "").strip() == "gateway" else SimulatedSMS()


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


# --- Firebase Cloud Messaging: the phone app's alarm (Stage 37) -------------------------------

FCM_HOST = "fcm.googleapis.com"  # the only host this channel talks to (no address from outside)
FCM_SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
FCM_DEFAULT_KEY = Path(__file__).resolve().parent.parent / "secrets" / "fcm.json"
FCM_TOKEN = re.compile(r"[A-Za-z0-9_:\-]{100,4096}")
FCM_MAX_BYTES = 4000  # Firebase allows 4096 bytes of data
TOPIC = re.compile(r"hz-[a-z0-9_]{1,32}(-test)?")


def topic_for(region: str, is_test: bool) -> str:
    """Stage 38: one Firebase topic per region pack, TEST and live apart. A phone subscribes to
    its region's topic itself, so the server never learns which phones follow it; Firebase
    learns only the region."""
    name = f"hz-{region}-test" if is_test else f"hz-{region}"
    if not TOPIC.fullmatch(name):
        raise ValueError(f"bad topic {name!r}")
    return name


def topic_data(raw_body: str, alert: Alert, texts: list[AlertText]) -> dict[str, str]:
    """A region broadcast: the signed message as issued, and its wording in each language of the
    region (text_en, text_hi, ...) for display only. Wording bodies are dropped, longest first,
    if the message would not fit in Firebase's 4 KB."""
    data = {"v": "1", "alert": raw_body}
    shown = {t.language: push_payload(alert, t) for t in texts}
    for lang, p in shown.items():
        data[f"text_{lang}"] = json.dumps({"title": p["title"], "body": p["body"], "lang": lang},
                                          ensure_ascii=False)  # fmt: skip

    def size() -> int:
        return len(json.dumps(data, ensure_ascii=False).encode())

    for lang in sorted(shown, key=lambda k: -len(data[f"text_{k}"])):
        if size() <= FCM_MAX_BYTES:
            break
        data[f"text_{lang}"] = json.dumps({"title": shown[lang]["title"], "body": "",
                                           "lang": lang}, ensure_ascii=False)  # fmt: skip
    return data


def fcm_key_path() -> Path:
    return Path(os.getenv("FCM_SERVICE_ACCOUNT_PATH") or FCM_DEFAULT_KEY)


def fcm_data(raw_body: str, alert: Alert, text: AlertText) -> dict[str, str]:
    """The data message for the app. `alert` is the signed message exactly as issued: the phone
    checks it (alert key, signature, expiry, sequence) and decides from it alone whether to ring
    (relay/alarm.py). `text` is the rendered wording for display only, never for a decision."""
    shown = push_payload(alert, text)
    data = {
        "v": "1",
        "alert": raw_body,
        "text": json.dumps(
            {"title": shown["title"], "body": shown["body"], "lang": text.language},
            ensure_ascii=False,
        ),  # fmt: skip
    }
    if len(json.dumps(data, ensure_ascii=False).encode()) > FCM_MAX_BYTES:
        data["text"] = json.dumps({"title": shown["title"], "body": "", "lang": text.language},
                                  ensure_ascii=False)  # fmt: skip
    return data


class FcmPush:
    """Data messages to the HazardLens app through Firebase Cloud Messaging (HTTP v1).

    Needs a Firebase service-account key (NEEDS_FROM_ME item 6) at FCM_SERVICE_ACCOUNT_PATH
    (default secrets/fcm.json, gitignored). Without it every send is skipped with that reason, so
    the rest of delivery runs. High priority, so Android wakes the app even in Doze; the alert
    id collapses older messages of the same alert. `token_source` and `client` are for tests (a
    fake Firebase); this process, like the rest of delivery, is never the API."""

    name = "fcm"

    def __init__(self, key_path: Path | None = None, token_source=None, client=None,
                 project_id: str | None = None):  # fmt: skip
        self.key_path = key_path or fcm_key_path()
        self.token_source = token_source
        self.client = client
        self.project_id = project_id

    def ready(self) -> bool:
        return self.token_source is not None or self.key_path.is_file()

    def _access_token(self) -> str:
        if self.token_source is not None:
            return self.token_source()
        from google.auth.transport.requests import Request
        from google.oauth2 import service_account

        creds = getattr(self, "_creds", None)
        if creds is None:
            creds = service_account.Credentials.from_service_account_file(
                str(self.key_path), scopes=[FCM_SCOPE]
            )
            self._creds = creds
            self.project_id = self.project_id or creds.project_id
        if not creds.valid:
            creds.refresh(Request())
        return creds.token

    def send(self, contact: dict, alert: Alert, text: AlertText, ttl: int,
             raw_body: str | None = None) -> Result:  # fmt: skip
        token = contact.get("token", "")
        if not self.ready():
            return Result("skipped", "Firebase not set up (NEEDS_FROM_ME item 6)")
        if not FCM_TOKEN.fullmatch(token):
            return Result("failed", "not a Firebase registration token", gone=True)
        if raw_body is None:
            raw_body = json.dumps(alert.model_dump(mode="json"), ensure_ascii=False)
        return self._post({"token": token}, fcm_data(raw_body, alert, text), alert, ttl)

    def send_topic(self, topic: str, alert: Alert, texts: list[AlertText], ttl: int,
                   raw_body: str) -> Result:  # fmt: skip
        """Stage 38: the region broadcast; every phone of the region filters it itself."""
        if not self.ready():
            return Result("skipped", "Firebase not set up (NEEDS_FROM_ME item 6)")
        if not TOPIC.fullmatch(topic):
            return Result("failed", f"bad topic {topic!r}")
        result = self._post({"topic": topic}, topic_data(raw_body, alert, texts), alert, ttl)
        result.gone = False  # a topic cannot be uninstalled
        if result.status == "sent":
            result.detail = f"{topic} {result.detail or ''}".strip()
        return result

    def _post(self, target: dict, data: dict, alert: Alert, ttl: int) -> Result:
        import httpx

        try:
            access = self._access_token()
        except Exception as exc:  # credentials or network
            return Result("failed", f"Firebase login: {type(exc).__name__}: {exc}"[:200])
        message = {
            "message": {
                **target,
                "data": data,
                "android": {
                    "priority": "HIGH",
                    "ttl": f"{max(60, ttl)}s",
                    "collapse_key": alert.alert_id[:64],
                },
            }
        }
        url = f"https://{FCM_HOST}/v1/projects/{self.project_id}/messages:send"
        client = self.client or httpx.Client(timeout=15)
        try:
            resp = client.post(url, json=message, headers={"Authorization": f"Bearer {access}"})
        except Exception as exc:  # network
            return Result("failed", f"{type(exc).__name__}: {exc}"[:200])
        finally:
            if self.client is None:
                client.close()
        if resp.status_code == 200:
            return Result("sent", detail=resp.json().get("name", "")[-60:])
        try:
            error = resp.json().get("error", {})
        except ValueError:
            error = {}
        codes = {d.get("errorCode") for d in error.get("details", []) if isinstance(d, dict)}
        gone = resp.status_code == 404 or "UNREGISTERED" in codes or (
            resp.status_code == 400 and "INVALID_ARGUMENT" in codes and "token" in
            str(error.get("message", "")).lower()
        )  # fmt: skip
        reason = "app uninstalled or token expired" if gone else (
            f"Firebase said {resp.status_code} {error.get('status', '')}".strip())  # fmt: skip
        return Result("failed", reason[:200], gone=gone)

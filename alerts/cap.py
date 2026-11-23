"""CAP 1.2 export of one alert message (Stage 13).

Common Alerting Protocol 1.2 (OASIS), the format SACHET and most national systems exchange.
Elements follow the order the CAP schema requires. Times are in IST with an explicit offset
(CAP forbids "Z"). The Ed25519 signature of the JSON message travels as parameters; the XML
itself carries no XML signature.

Each message is its own CAP message: identifier hazardlens-{alert_id}-{sequence}. An update or
cancel lists every earlier message of the alert in <references>.

Stage 16: one <info> block per language (en-IN, hi-IN, mr-IN), with the headline, validity and
instruction rendered from the templates (alerts/render.py). A live message carries only the
languages a native speaker has signed off, and English.
"""

from datetime import datetime, timedelta, timezone
from xml.etree import ElementTree as ET

from alerts import render
from api.schemas import Alert, AlertText, Hazard, MessageType, Severity, Trust

NS = "urn:oasis:names:tc:emergency:cap:1.2"
SENDER = "hazardlens.prototype"
SENDER_NAME = "HazardLens (decision-support prototype, not an official warning)"
IST = timezone(timedelta(hours=5, minutes=30))

CATEGORY = {Hazard.FLOOD: "Met", Hazard.HEAT: "Health"}
CAP_SEVERITY = {
    Severity.RED: "Severe",
    Severity.ORANGE: "Moderate",
    Severity.YELLOW: "Minor",
    Severity.GREEN: "Minor",
}
CERTAINTY = {Trust.HIGH: "Likely", Trust.MEDIUM: "Likely", Trust.LOW: "Possible"}
MSG_TYPE = {MessageType.ALERT: "Alert", MessageType.UPDATE: "Update", MessageType.CANCEL: "Cancel"}

# action_code -> CAP responseType values (the words are in alerts/templates/)
RESPONSES = {
    "FLOOD_AVOID_LOW_ROADS": ["Avoid", "Prepare"],
    "FLOOD_MOVE_UP": ["Prepare", "Evacuate"],
    "HEAT_LIMIT_SUN": ["Prepare"],
    "HEAT_STAY_COOL": ["Shelter", "Prepare"],
    "ALL_CLEAR": ["AllClear"],
}


def cap_time(when: datetime) -> str:
    return when.astimezone(IST).replace(microsecond=0).isoformat()


def identifier(alert_id: str, sequence: int) -> str:
    return f"hazardlens-{alert_id}-{sequence}"


def _sub(parent: ET.Element, tag: str, value: str | None = None) -> ET.Element:
    el = ET.SubElement(parent, f"{{{NS}}}{tag}")
    if value is not None:
        el.text = value
    return el


def polygon_text(ring: list[tuple[float, float]]) -> str:
    """CAP polygon: 'lat,lon' pairs separated by spaces, closed (first = last), 4+ points."""
    points = list(ring)
    if points[0] != points[-1]:
        points.append(points[0])
    if len(points) < 4:
        raise ValueError("a CAP polygon needs at least 4 points")
    return " ".join(f"{lat:.5f},{lon:.5f}" for lon, lat in points)


def headline(alert: Alert, text: AlertText) -> str:
    return f"TEST. {text.headline}" if alert.is_test else text.headline


def to_cap(
    alert: Alert,
    ward_name: str,
    polygons: list[list[tuple[float, float]]] | None = None,
    earlier: list[Alert] | None = None,
    languages=render.LANGUAGES,
) -> str:
    """CAP 1.2 XML for one signed message. `polygons`: the ward's outer rings as (lon, lat);
    `earlier`: the alert's previous messages, for <references>; one <info> per language it
    may go out in."""
    if alert.signature is None:
        raise ValueError("only signed messages are exported")
    ET.register_namespace("", NS)
    root = ET.Element(f"{{{NS}}}alert")
    _sub(root, "identifier", identifier(alert.alert_id, alert.sequence))
    _sub(root, "sender", SENDER)
    _sub(root, "sent", cap_time(alert.issued_at))
    _sub(root, "status", "Test" if alert.is_test else "Actual")
    _sub(root, "msgType", MSG_TYPE[alert.message_type])
    _sub(root, "source", f"HazardLens run {alert.run_id}" if alert.run_id else "HazardLens")
    _sub(root, "scope", "Public")
    if alert.is_test:
        _sub(root, "note", "TEST message from a prototype. Take no action.")
    if alert.message_type != MessageType.ALERT and earlier:
        refs = [
            f"{SENDER},{identifier(e.alert_id, e.sequence)},{cap_time(e.issued_at)}"
            for e in sorted(earlier, key=lambda e: e.sequence)
            if e.sequence < alert.sequence
        ]
        if refs:
            _sub(root, "references", " ".join(refs))
    _sub(root, "incidents", alert.alert_id)

    texts, _ = render.render_all(alert, languages)
    for text in texts.values():
        _info(root, alert, text, ward_name, polygons or [])

    ET.indent(root)
    return ET.tostring(root, encoding="unicode", xml_declaration=True)


def _info(root, alert: Alert, text: AlertText, ward_name: str, polygons: list) -> None:
    info = _sub(root, "info")
    _sub(info, "language", text.cap_language)
    _sub(info, "category", CATEGORY[alert.hazard])
    _sub(info, "event", text.event)
    for response in RESPONSES.get(alert.action_code, ["Monitor"]):
        _sub(info, "responseType", response)
    cancelled = alert.message_type == MessageType.CANCEL
    soon = alert.onset is None or alert.onset <= alert.issued_at
    _sub(info, "urgency", "Past" if cancelled else ("Immediate" if soon else "Expected"))
    _sub(info, "severity", CAP_SEVERITY[alert.severity])
    _sub(info, "certainty", "Unlikely" if cancelled else CERTAINTY[alert.trust])
    _sub(info, "eventCode").extend(_value_pair("HazardLens", alert.action_code))
    _sub(info, "effective", cap_time(alert.issued_at))
    if alert.onset is not None:
        _sub(info, "onset", cap_time(alert.onset))
    _sub(info, "expires", cap_time(alert.expires_at))
    _sub(info, "senderName", SENDER_NAME)
    _sub(info, "headline", headline(alert, text))
    description = " ".join(([text.until] if text.until else []) + text.notes)
    if description:
        _sub(info, "description", description)
    _sub(info, "instruction", text.instruction)
    _sub(info, "contact", text.footer[0])
    for name, value in (
        ("alert_id", alert.alert_id),
        ("sequence", str(alert.sequence)),
        ("trust", alert.trust.value),
        ("key_id", alert.key_id),
        ("signature_ed25519", alert.signature),
        ("template_sha256", text.template_sha256),
        ("template_reviewed", "yes" if text.reviewed else "no"),
    ):
        _sub(info, "parameter").extend(_value_pair(f"HazardLens:{name}", value))

    area = _sub(info, "area")
    _sub(area, "areaDesc", f"Mumbai, BMC ward {ward_name}")
    for ring in polygons:
        _sub(area, "polygon", polygon_text(ring))
    _sub(area, "geocode").extend(_value_pair("BMC ward", alert.ward_id))


def _value_pair(name: str, value: str) -> list[ET.Element]:
    a, b = ET.Element(f"{{{NS}}}valueName"), ET.Element(f"{{{NS}}}value")
    a.text, b.text = name, value
    return [a, b]

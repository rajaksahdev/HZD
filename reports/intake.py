"""Citizen reports (Stage 19): take a report, store it, and give it a validation score.

A report says "flooding here" (with an optional water level, photo and note) or "no flooding
here", at a place and time. It must be inside one of the 24 wards, not in the future and not
older than 48 hours. Devices are limited to 5 reports an hour and 20 a day, counted by a keyed
hash of a random token the page keeps in the browser (not by IP address).

The validation score (0 to 1) helps a person decide which reports to check first. It does not
make a report true: a report becomes a label for retraining only when an operator validates it
(reports/review.py, Stage 20). Signals, each 0 to 1, and their weights:

- model (0.30): what the HazardLens flood run for that ward and time said. Flooding reported
  where the run gave probability p scores p; no flooding scores 1 - p. No run for that time:
  0.5.
- nearby (0.25): other devices' reports within 500 m and 3 hours. (1 + agreeing) /
  (2 + agreeing + disagreeing): 0.5 with none, rising as others agree.
- known_spot (0.15): a flooding report within 250 m of a place in the flood label table
  (labels/flood_events.csv) scores 1, elsewhere 0.4; a no-flooding report scores 0.5 either way.
- evidence (0.15): flooding with a photo 0.5, a water level between 5 and 150 cm 0.3, a note
  0.2; an implausible level (over 200 cm) counts against. No flooding: 0.5, 1 with a photo.
- timely (0.15): sent within 1 hour of what it describes 1, 6 hours 0.7, 24 hours 0.4, later 0.1.

The weights are a starting point, not fitted: no reviewed reports exist yet to fit them on.
"""

import csv
import json
import math
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from api.config import ROOT
from api.db import CitizenReportRow
from delivery import keys, seal
from reports import photos

WEIGHTS = {"model": 0.30, "nearby": 0.25, "known_spot": 0.15, "evidence": 0.15, "timely": 0.15}
NEARBY_M = 500
NEARBY_HOURS = 3
SPOT_M = 250
PER_HOUR, PER_DAY = 5, 20
MAX_AGE = timedelta(hours=48)
LABELS = ROOT / "labels" / "flood_events.csv"


class Refused(ValueError):
    """A report that is not accepted; the message says why."""


class TooMany(Refused):
    """The device sent too many reports."""


@dataclass
class Submission:
    lat: float
    lon: float
    flooding: bool
    device_token: str
    observed_at: datetime | None = None
    water_level_cm: int | None = None
    text: str | None = None
    language: str = "en"
    photo: bytes | None = None
    is_test: bool = False  # set by the demo and tests only; the API never passes it


def metres(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6_371_000
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def device_hash(token: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_-]{16,64}", token or ""):
        raise Refused("a device token (16 to 64 letters, digits, - or _)")
    return seal.lookup(keys.pepper(), "device", token)


def ward_at(conn, lat: float, lon: float) -> str | None:
    return conn.execute(
        text(
            "SELECT ward_id FROM wards "
            "WHERE ST_Contains(geometry, ST_SetSRID(ST_Point(:lon, :lat), 4326)) LIMIT 1"
        ),
        {"lat": lat, "lon": lon},
    ).scalar()


# --- Signals --------------------------------------------------------------------------------


def model_signal(conn, ward: str, when: datetime, flooding: bool) -> tuple[float, str]:
    row = conn.execute(
        text(
            "SELECT w.probability, w.run_id FROM ward_risk w JOIN risk_runs r USING (run_id) "
            "WHERE w.ward_id = :w AND w.hazard = 'flood' "
            "AND w.valid_from <= :t AND :t < w.valid_to ORDER BY r.issued_at DESC LIMIT 1"
        ),
        {"w": ward, "t": when},
    ).first()
    if row is None:
        return 0.5, "no flood run for that time"
    p = float(row.probability)
    return (p if flooding else 1 - p), f"{row.run_id}: flood probability {p:.2f}"


def nearby_signal(
    session: Session,
    lat: float,
    lon: float,
    when: datetime,
    flooding: bool,
    device: str,
    exclude: str | None = None,
    is_test: bool = False,
) -> tuple[float, str]:
    """TEST reports (the demo's) and real ones never count towards each other."""
    box = NEARBY_M / 111_000 * 1.5
    rows = session.scalars(
        select(CitizenReportRow).where(
            CitizenReportRow.lat.between(lat - box, lat + box),
            CitizenReportRow.lon.between(lon - box, lon + box),
            CitizenReportRow.observed_at.between(
                when - timedelta(hours=NEARBY_HOURS), when + timedelta(hours=NEARBY_HOURS)
            ),
            CitizenReportRow.device != device,
            CitizenReportRow.status != "rejected",
            CitizenReportRow.is_test.is_(is_test),
        )
    )
    same = other = 0
    devices: set[tuple[str, bool]] = set()
    for r in rows:
        if r.id == exclude or metres(lat, lon, r.lat, r.lon) > NEARBY_M:
            continue
        if (r.device, r.flooding) in devices:  # one vote per device and answer
            continue
        devices.add((r.device, r.flooding))
        same += r.flooding == flooding
        other += r.flooding != flooding
    return (1 + same) / (2 + same + other), f"{same} agree, {other} disagree nearby"


def known_spots() -> list[tuple[float, float]]:
    out = []
    with open(LABELS, encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if row.get("flooded") == "1" and row.get("lat") and row.get("lon"):
                out.append((float(row["lat"]), float(row["lon"])))
    return out


def spot_signal(lat: float, lon: float, flooding: bool) -> tuple[float, str]:
    if not flooding:
        return 0.5, "no-flooding report"
    near = min((metres(lat, lon, a, b) for a, b in known_spots()), default=math.inf)
    if near <= SPOT_M:
        return 1.0, f"{near:.0f} m from a reported flooding place"
    return 0.4, "not near a reported flooding place"


def evidence_signal(
    flooding: bool, photo: bool, level: int | None, note: bool
) -> tuple[float, str]:
    if not flooding:
        return (1.0, "photo") if photo else (0.5, "button only")
    value = 0.5 * photo + 0.2 * note
    if level is not None:
        value += 0.3 if 5 <= level <= 150 else (-0.3 if level > 200 else 0.0)
    parts = [
        p
        for p, on in (("photo", photo), (f"level {level} cm", level is not None), ("note", note))
        if on
    ]
    return max(0.0, min(1.0, value)), ", ".join(parts) or "nothing but the report"


def timely_signal(observed: datetime, received: datetime) -> tuple[float, str]:
    hours = (received - observed).total_seconds() / 3600
    value = 1.0 if hours <= 1 else 0.7 if hours <= 6 else 0.4 if hours <= 24 else 0.1
    return value, f"sent {hours:.1f} h after"


def score(session: Session, row: CitizenReportRow) -> tuple[float, dict]:
    conn = session.connection()
    parts = {
        "model": model_signal(conn, row.ward_id, row.observed_at, row.flooding),
        "nearby": nearby_signal(
            session,
            row.lat,
            row.lon,
            row.observed_at,
            row.flooding,
            row.device,
            row.id,
            bool(row.is_test),
        ),
        "known_spot": spot_signal(row.lat, row.lon, row.flooding),
        "evidence": evidence_signal(
            row.flooding, row.photo is not None, row.water_level_cm, bool(row.text)
        ),
        "timely": timely_signal(row.observed_at, row.created_at),
    }
    total = sum(WEIGHTS[k] * v for k, (v, _) in parts.items())
    detail = {
        k: {"value": round(v, 3), "weight": WEIGHTS[k], "why": why} for k, (v, why) in parts.items()
    }
    return round(total, 3), detail


# --- Intake ---------------------------------------------------------------------------------


def submit(session: Session, s: Submission, now: datetime | None = None) -> CitizenReportRow:
    now = now or datetime.now(UTC)
    device = device_hash(s.device_token)

    def recent(hours: int) -> int:
        return session.scalar(
            select(func.count(CitizenReportRow.id)).where(
                CitizenReportRow.device == device,
                CitizenReportRow.created_at > now - timedelta(hours=hours),
            )
        )

    if recent(1) >= PER_HOUR or recent(24) >= PER_DAY:
        raise TooMany(f"at most {PER_HOUR} reports an hour and {PER_DAY} a day from one device")
    if not (-90 <= s.lat <= 90 and -180 <= s.lon <= 180):
        raise Refused("a latitude and longitude")
    lat, lon = round(s.lat, 4), round(s.lon, 4)
    ward = ward_at(session.connection(), lat, lon)
    if ward is None:
        raise Refused("a place inside Mumbai's 24 wards")
    observed = (s.observed_at or now).astimezone(UTC)
    if observed > now + timedelta(minutes=10) or observed < now - MAX_AGE:
        raise Refused("a time in the last 48 hours")
    if s.water_level_cm is not None and not 0 <= s.water_level_cm <= 300:
        raise Refused("a water level from 0 to 300 cm")
    if s.water_level_cm and not s.flooding:
        raise Refused("no water level on a no-flooding report")
    note = (s.text or "").strip()[:500] or None
    if s.language not in ("en", "hi", "mr"):
        raise Refused("a language: en, hi or mr")
    photo = photos.store(s.photo).name if s.photo else None
    row = CitizenReportRow(
        id=secrets.token_hex(8),
        created_at=now,
        observed_at=observed,
        lat=lat,
        lon=lon,
        ward_id=ward,
        flooding=s.flooding,
        water_level_cm=s.water_level_cm if s.flooding else None,
        text=note,
        language=s.language,
        photo=photo,
        device=device,
        score=0.0,
        score_parts="{}",
        status="pending",
        is_test=s.is_test,
    )
    session.add(row)
    session.flush()
    row.score, parts = score(session, row)
    row.score_parts = json.dumps(parts, ensure_ascii=False)
    return row


def rescore(session: Session, since: datetime | None = None) -> int:
    """Score pending reports again: later reports nearby change the 'nearby' signal."""
    q = select(CitizenReportRow).where(CitizenReportRow.status == "pending")
    if since:
        q = q.where(CitizenReportRow.observed_at >= since)
    n = 0
    for row in session.scalars(q):
        row.score, parts = score(session, row)
        row.score_parts = json.dumps(parts, ensure_ascii=False)
        n += 1
    return n

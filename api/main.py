"""HazardLens API: ward risk from PostGIS for the map and other clients.

uvicorn api.main:app --reload            then open http://localhost:8000 (map) or /docs (API)

GET /v1/health                  database reachable?
GET /v1/runs?hazard=            recent risk runs, newest first
GET /v1/wards?hazard=&run_id=   GeoJSON of the 24 wards with their risk, for the map
GET /v1/wards/{ward_id}/risk    risk for one ward
GET /v1/risk?lat=&lon=          risk for the ward containing a point
GET /v1/impact?hazard=&run_id=  people at risk, impact score and nearest shelter per ward
GET /v1/wards/{ward_id}/impact  the same for one ward, with its routes as GeoJSON
GET /v1/facilities?kind=        hospitals and shelter candidates as GeoJSON
GET /v1/alerts?hazard=&ward_id=&at=   signed alerts active now (or at a time)
GET /v1/alerts/{alert_id}       every signed message of one alert, in sequence
GET /v1/alerts/{alert_id}/cap   the latest (or ?sequence=) message as CAP 1.2 XML
GET /v1/alert-keys              public keys to check alert signatures (Ed25519)
GET /v1/alerts/{alert_id}/text?lang=&sequence=       the message in en, hi or mr (Stage 16)
GET /v1/alerts/{alert_id}/card.svg?lang=&sequence=   its picture and colour card
GET /v1/alerts/{alert_id}/audio.wav?lang=&sequence=  its spoken version (MMS-TTS, made once)
GET /v1/languages               alert languages and whether a native speaker signed them off
GET /v1/ask?q=&lang=            the assistant (Stage 17): risk, shelter and alert answers from
POST /v1/ask                    templates and this API; advice quoted from official guidance
GET /v1/push/key                VAPID public key for web push (Stage 18)
POST /v1/push/subscribe         a browser's push subscription for some wards (stored sealed)
POST /v1/push/unsubscribe       end it
GET /v1/feed/cap.atom           Atom feed of signed alert messages with links to their CAP files
GET /v1/deliveries?alert_id=    the delivery log by channel (no contact details)
POST /v1/reports                a citizen report, photo optional (Stage 19): stored and scored
GET /v1/reports?hours=&ward_id= recent reports for the map (no notes, photos or devices)
GET /v1/official-alerts?at=&ward_id=   SACHET (NDMA) alerts in force for the 24 wards, the
                                latest from Maharashtra, and how fresh the feed is (Stage 14)

Alerts are only read here: the engine that signs them (alerts/engine.py) runs elsewhere with the
private key, which this process never opens.

hazard is flood (default), heat or landslide. Without run_id the newest run of that hazard
valid now is used. Every answer carries the data age and the on-screen
warnings (TEST data, stale data, out-of-date validity, wards at orange or red).
"""

import json
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated

from fastapi import (
    Depends,
    FastAPI,
    File,
    Form,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
)
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import Connection, text
from sqlalchemy.exc import OperationalError

from alerts import card, render, voice
from alerts.engine import cap_xml, messages
from api import command_view, regions_view, routes_view, safe_places_view
from api.db import SessionLocal, engine
from api.schemas import (
    SCHEMA_VERSION,
    Alert,
    AlertText,
    AssistantAnswer,
    CitizenReport,
    Hazard,
    Route,
    Severity,
    WardImpact,
    WardRisk,
)

STALE_MINUTES = 180  # the pipeline runs hourly; three hours without new data means it stopped
WARN_LEVELS = (Severity.RED, Severity.ORANGE)
IST = timezone(timedelta(hours=5, minutes=30))
WEB_DIST = Path(__file__).resolve().parents[1] / "web" / "dist"
DISCLAIMER = (
    "Decision-support prototype. Official warnings come from IMD, NDMA and the Maharashtra "
    "state authorities."
)

app = FastAPI(title="HazardLens API", version=SCHEMA_VERSION, description=DISCLAIMER)


class RunInfo(BaseModel):
    run_id: str
    hazard: str | None = None
    issued_at: datetime
    data_time: datetime
    data_age_minutes: int
    rain_source: str
    model: str
    is_test: bool
    note: str | None
    valid_from: datetime | None
    valid_to: datetime | None


class RiskAnswer(BaseModel):
    ward_id: str
    name: str
    run: RunInfo | None
    risks: list[WardRisk]
    warnings: list[str]
    disclaimer: str = DISCLAIMER


def get_conn():
    try:
        with engine.connect() as conn:
            yield conn
    except OperationalError as exc:
        raise HTTPException(503, "database not reachable") from exc


Conn = Annotated[Connection, Depends(get_conn)]


# --- Pure helpers (tested without a database) ---------------------------------------------


def minutes_between(earlier: datetime, later: datetime) -> int:
    return max(0, int((later - earlier).total_seconds() // 60))


def describe_age(minutes: int) -> str:
    if minutes < 120:
        return f"{minutes} minutes"
    if minutes < 48 * 60:
        return f"{minutes // 60} hours"
    return f"{minutes // (24 * 60)} days"


RUN_COMMAND = {
    Hazard.FLOOD: "python -m models.risk --date today",
    Hazard.HEAT: "python -m models.heat --date today",
    Hazard.LANDSLIDE: "python -m models.landslide_risk --date today",
}
CAVEAT = {  # shown with every run of the hazard, whatever the forecast trust
    Hazard.FLOOD: (
        "Provisional: the flood labels are unreviewed and the model warns far more often "
        "than a heavy-rain rule. Treat levels as indicative."
    ),
    Hazard.LANDSLIDE: (
        "Indicative: susceptibility is on 1 km cells from a news-based catalogue, and the "
        "levels say how landslide-like the rain is, not the chance of a landslide."
    ),
}
LOW_TRUST = {  # Stage 11: trust is how much the forecast models disagree
    Hazard.FLOOD: "the rain forecast models disagree",
    Hazard.HEAT: "the temperature forecast models disagree",
    Hazard.LANDSLIDE: "the rain forecast models disagree",
}
EXPOSED = {  # ward_vulnerability column of the people each hazard reaches (Stages 12 and 15)
    Hazard.FLOOD: "low_lying_pop",
    Hazard.HEAT: "population",
    Hazard.LANDSLIDE: "hillside_pop",
}
AVOIDS = {  # what a run's own routes keep off
    Hazard.FLOOD: "roads likely to flood",
    Hazard.LANDSLIDE: "roads on or below hillsides",
}


def warnings_for(
    run: RunInfo | None, risks: list[WardRisk], now: datetime, hazard: Hazard = Hazard.FLOOD
) -> list[str]:
    """On-screen warnings, most important first."""
    hazard = Hazard(run.hazard) if run and run.hazard else hazard
    if run is None:
        command = RUN_COMMAND.get(hazard, "")
        return [f"No risk run for {hazard.value} in the database yet. Run: {command}"]
    out = []
    if run.is_test:
        out.append("TEST data: a hindcast or demo run, not a warning.")
    if run.valid_to and run.valid_to <= now:
        day = run.valid_from.astimezone(IST).strftime("%d %b %Y")
        out.append(f"Out of date: this risk was for {day}, not today.")
    elif run.valid_from and run.valid_from > now:
        day = run.valid_from.astimezone(IST).strftime("%d %b %Y")
        out.append(f"This risk is for {day}, a future day.")
    if run.data_age_minutes > STALE_MINUTES:
        out.append(f"Stale data: the newest input is {describe_age(run.data_age_minutes)} old.")
    for level in WARN_LEVELS:
        wards = sorted(r.ward_id for r in risks if r.severity == level)
        if wards:
            listed = ", ".join(wards) if len(wards) <= 8 else f"{len(wards)} wards"
            out.append(f"{hazard.value.capitalize()} risk {level.value.upper()}: {listed}.")
    degraded = [r.ward_id for r in risks if r.degraded]
    if degraded:
        out.append(f"Fallback rules used for {len(degraded)} wards.")
    if hazard in CAVEAT and any(r.severity != Severity.GREEN for r in risks):
        out.append(CAVEAT[hazard])
    low = sorted(r.ward_id for r in risks if r.trust.value == "low")
    if low:
        listed = ", ".join(low) if len(low) <= 8 else f"{len(low)} wards"
        reason = LOW_TRUST.get(hazard, "the inputs are uncertain")
        out.append(f"Low trust in {listed}: {reason}. Treat levels there as indicative.")
    return out


def impact_rows(
    hazard: Hazard,
    run: RunInfo | None,
    risks: list[WardRisk],
    vulnerability: dict[str, dict],
    routes: dict[tuple[str, str], Route],
) -> list[WardImpact]:
    """Stage 12: people at risk = probability x people exposed (flood: on low-lying land; heat:
    everyone; landslide: on or below hillsides, Stage 15); impact score = people at risk x
    (0.5 + vulnerability index)."""
    by_ward = {r.ward_id: r for r in risks}
    out = []
    for ward_id in sorted(set(vulnerability) | set(by_ward)):
        v, r = vulnerability.get(ward_id), by_ward.get(ward_id)
        exposed = None
        if v is not None:
            exposed = v.get(EXPOSED.get(hazard, "population"))
        people = score = None
        if r is not None and exposed is not None:
            people = r.probability * exposed
            score = people * (0.5 + v["vulnerability_index"])
        out.append(
            WardImpact(
                ward_id=ward_id,
                hazard=hazard,
                run_id=run.run_id if run else None,
                population=v["population"] if v else None,
                exposed=exposed,
                vulnerability_index=v["vulnerability_index"] if v else None,
                probability=r.probability if r else None,
                severity=r.severity if r else None,
                people_at_risk=None if people is None else round(people),
                impact_score=None if score is None else round(score),
                shelter=routes.get((ward_id, "shelter")),
                hospital=routes.get((ward_id, "hospital")),
            )
        )
    return out


def route_warnings(
    hazard: Hazard, run: RunInfo | None, risks: list[WardRisk], routes_run: str | None
) -> list[str]:
    """Say when the routes shown do not avoid the roads this run puts at risk."""
    if routes_run is None:
        return ["No routes yet. Run: python -m models.impact --build"]
    hot = any(r.severity in WARN_LEVELS for r in risks)
    if hazard in AVOIDS and run and hot and routes_run != run.run_id:
        return [
            f"Routes shown do not avoid {AVOIDS[hazard]} in this run. "
            f"Run: python -m models.impact --routes {run.run_id}"
        ]
    return []


# --- Queries --------------------------------------------------------------------------------


def find_run(
    conn, run_id: str | None, now: datetime, hazard: Hazard = Hazard.FLOOD
) -> RunInfo | None:
    """The named run, or else the newest run of the hazard valid now, or else its newest run."""
    where = "WHERE r.run_id = :run_id" if run_id else "WHERE w.hazard = :hazard"
    row = (
        conn.execute(
            text(
                f"""
                SELECT r.*, min(w.valid_from) AS valid_from, max(w.valid_to) AS valid_to,
                       min(w.hazard) AS hazard
                FROM risk_runs r LEFT JOIN ward_risk w ON w.run_id = r.run_id
                {where}
                GROUP BY r.run_id
                ORDER BY coalesce(min(w.valid_from) <= :now AND :now < max(w.valid_to), false)
                         DESC, r.issued_at DESC
                LIMIT 1
                """
            ),
            {"run_id": run_id, "now": now, "hazard": hazard.value},
        )
        .mappings()
        .first()
    )
    if row is None:
        if run_id:
            raise HTTPException(404, f"no run {run_id}")
        return None
    return RunInfo(**row, data_age_minutes=minutes_between(row["data_time"], now))


def ward_risks(conn, run: RunInfo | None, ward_id: str | None = None) -> list[WardRisk]:
    if run is None:
        return []
    rows = (
        conn.execute(
            text(
                "SELECT ward_id, hazard, valid_from, valid_to, probability, severity, trust, "
                "run_id, degraded, value, unit FROM ward_risk WHERE run_id = :run_id "
                "AND (CAST(:ward_id AS text) IS NULL OR ward_id = :ward_id) ORDER BY ward_id"
            ),
            {"run_id": run.run_id, "ward_id": ward_id},
        )
        .mappings()
        .all()
    )
    return [WardRisk(**row, data_age_minutes=run.data_age_minutes) for row in rows]


def has_table(conn, name: str) -> bool:
    return conn.execute(text("SELECT to_regclass(:n) IS NOT NULL"), {"n": name}).scalar()


def vulnerability_by_ward(conn) -> dict[str, dict]:
    if not has_table(conn, "ward_vulnerability"):
        return {}
    rows = conn.execute(text("SELECT * FROM ward_vulnerability")).mappings()
    return {r["ward_id"]: dict(r) for r in rows}


ROUTE_FIELDS = (
    "ward_id, kind, run_id, status, facility_id, facility_name, distance_m, baseline_m, "
    "avoided_km, people_cut_off"
)


def routes_for(
    conn, run: RunInfo | None, ward_id: str | None = None, geometry: bool = False
) -> tuple[str | None, dict[tuple[str, str], Route], dict]:
    """Routes for the run, or else the baseline routes (which avoid nothing). Returns the run id
    the routes belong to, the routes by (ward, kind) and, if asked, their GeoJSON lines."""
    if not has_table(conn, "ward_route"):
        return None, {}, {}
    geom = ", ST_AsGeoJSON(geometry, 6) AS geom" if geometry else ""
    for run_id in ([run.run_id] if run else []) + ["baseline"]:
        rows = (
            conn.execute(
                text(
                    f"SELECT {ROUTE_FIELDS}{geom} FROM ward_route WHERE run_id = :run_id "
                    "AND (CAST(:ward_id AS text) IS NULL OR ward_id = :ward_id)"
                ),
                {"run_id": run_id, "ward_id": ward_id},
            )
            .mappings()
            .all()
        )
        if rows:
            routes = {
                (r["ward_id"], r["kind"]): Route(**{k: v for k, v in r.items() if k != "geom"})
                for r in rows
            }
            lines = {(r["ward_id"], r["kind"]): r.get("geom") for r in rows}
            return run_id, routes, lines
    return None, {}, {}


def answer(conn, ward: dict, run_id: str | None, hazard: Hazard) -> RiskAnswer:
    now = datetime.now(UTC)
    run = find_run(conn, run_id, now, hazard)
    risks = ward_risks(conn, run, ward["ward_id"])
    return RiskAnswer(
        ward_id=ward["ward_id"],
        name=ward["name"],
        run=run,
        risks=risks,
        warnings=warnings_for(run, risks, now, hazard),
    )


# --- Routes ---------------------------------------------------------------------------------


@app.get("/v1/health")
def health(conn: Conn):
    conn.execute(text("SELECT 1"))
    return {"status": "ok", "schema_version": SCHEMA_VERSION}


@app.get("/v1/runs")
def runs(conn: Conn, limit: int = Query(20, ge=1, le=200), hazard: Hazard | None = None):
    rows = conn.execute(
        text(
            """
            SELECT r.run_id, r.issued_at, r.rain_source, r.is_test,
                   min(w.valid_from) AS valid_from, count(w.id) AS wards,
                   min(w.hazard) AS hazard
            FROM risk_runs r LEFT JOIN ward_risk w ON w.run_id = r.run_id
            GROUP BY r.run_id
            HAVING CAST(:hazard AS text) IS NULL OR min(w.hazard) = :hazard
            ORDER BY r.issued_at DESC LIMIT :limit
            """
        ),
        {"limit": limit, "hazard": hazard.value if hazard else None},
    ).mappings()
    return [dict(r) for r in rows]


@app.get("/v1/wards")
def wards_geojson(conn: Conn, run_id: str | None = None, hazard: Hazard = Hazard.FLOOD):
    now = datetime.now(UTC)
    run = find_run(conn, run_id, now, hazard)
    risks = {r.ward_id: r for r in ward_risks(conn, run)}
    shapes = conn.execute(
        text(
            "SELECT ward_id, name, "
            "ST_AsGeoJSON(ST_SimplifyPreserveTopology(geometry, 0.0002), 5) AS geom "
            "FROM wards ORDER BY ward_id"
        )
    ).mappings()
    impacts = {
        i.ward_id: i
        for i in impact_rows(hazard, run, list(risks.values()), vulnerability_by_ward(conn), {})
    }
    features = []
    for shape in shapes:
        risk = risks.get(shape["ward_id"])
        props = {"ward_id": shape["ward_id"], "name": shape["name"]}
        found = impacts.get(shape["ward_id"])
        if found and found.population is not None:
            props.update(
                population=found.population,
                vulnerability_index=found.vulnerability_index,
                people_at_risk=found.people_at_risk,
                impact_score=found.impact_score,
            )
        if risk:
            props.update(
                probability=risk.probability,
                severity=risk.severity.value,
                trust=risk.trust.value,
                degraded=risk.degraded,
                value=risk.value,
                unit=risk.unit,
            )
        features.append(
            {"type": "Feature", "geometry": json.loads(shape["geom"]), "properties": props}
        )
    return {
        "type": "FeatureCollection",
        "features": features,
        "hazard": run.hazard if run and run.hazard else hazard.value,
        "run": run.model_dump(mode="json") if run else None,
        "warnings": warnings_for(run, list(risks.values()), now, hazard),
        "disclaimer": DISCLAIMER,
    }


@app.get("/v1/wards/{ward_id}/risk", response_model=RiskAnswer)
def ward_risk(conn: Conn, ward_id: str, run_id: str | None = None, hazard: Hazard = Hazard.FLOOD):
    ward = (
        conn.execute(text("SELECT ward_id, name FROM wards WHERE ward_id = :w"), {"w": ward_id})
        .mappings()
        .first()
    )
    if ward is None:
        raise HTTPException(404, f"unknown ward {ward_id}; ids look like A, F-N, K-W")
    return answer(conn, dict(ward), run_id, hazard)


@app.get("/v1/risk", response_model=RiskAnswer)
def point_risk(
    conn: Conn,
    lat: float = Query(..., ge=-90, le=90),
    lon: float = Query(..., ge=-180, le=180),
    run_id: str | None = None,
    hazard: Hazard = Hazard.FLOOD,
):
    ward = (
        conn.execute(
            text(
                "SELECT ward_id, name FROM wards "
                "WHERE ST_Contains(geometry, ST_SetSRID(ST_Point(:lon, :lat), 4326)) LIMIT 1"
            ),
            {"lat": lat, "lon": lon},
        )
        .mappings()
        .first()
    )
    if ward is None:
        raise HTTPException(404, "the point is outside the 24 pilot wards of Mumbai")
    return answer(conn, dict(ward), run_id, hazard)


class ImpactAnswer(BaseModel):
    hazard: Hazard
    run: RunInfo | None
    routes_run_id: str | None  # the run whose roads the routes avoid, or "baseline"
    wards: list[WardImpact]
    warnings: list[str]
    disclaimer: str = DISCLAIMER


def impact_answer(conn, run_id: str | None, hazard: Hazard, ward_id: str | None = None):
    now = datetime.now(UTC)
    run = find_run(conn, run_id, now, hazard)
    hazard = Hazard(run.hazard) if run and run.hazard else hazard
    risks = ward_risks(conn, run, ward_id)
    routes_run, routes, lines = routes_for(conn, run, ward_id, geometry=ward_id is not None)
    vulnerability = vulnerability_by_ward(conn)
    if ward_id:
        vulnerability = {k: v for k, v in vulnerability.items() if k == ward_id}
    wards = impact_rows(hazard, run, risks, vulnerability, routes)
    warnings = route_warnings(hazard, run, risks, routes_run)
    if not vulnerability:
        warnings.insert(0, "No population data yet. Run: python -m models.impact --build")
    body = ImpactAnswer(
        hazard=hazard, run=run, routes_run_id=routes_run, wards=wards, warnings=warnings
    )
    return body, lines


@app.get("/v1/impact", response_model=ImpactAnswer)
def impact(conn: Conn, run_id: str | None = None, hazard: Hazard = Hazard.FLOOD):
    return impact_answer(conn, run_id, hazard)[0]


@app.get("/v1/wards/{ward_id}/impact")
def ward_impact(conn: Conn, ward_id: str, run_id: str | None = None, hazard: Hazard = Hazard.FLOOD):
    known = conn.execute(text("SELECT 1 FROM wards WHERE ward_id = :w"), {"w": ward_id}).first()
    if known is None:
        raise HTTPException(404, f"unknown ward {ward_id}; ids look like A, F-N, K-W")
    body, lines = impact_answer(conn, run_id, hazard, ward_id)
    features = []
    for ward in body.wards:
        for route in (ward.shelter, ward.hospital):
            line = lines.get((route.ward_id, route.kind)) if route else None
            if line:
                props = route.model_dump(mode="json", exclude={"schema_version"})
                features.append(
                    {"type": "Feature", "geometry": json.loads(line), "properties": props}
                )
    out = body.model_dump(mode="json")
    out["routes"] = {"type": "FeatureCollection", "features": features}
    return out


@app.get("/v1/facilities")
def facilities(conn: Conn, kind: str | None = None, ward_id: str | None = None):
    """kind: hospital, shelter (every shelter candidate), or a single kind such as school."""
    if not has_table(conn, "facilities"):
        return {"type": "FeatureCollection", "features": []}
    rows = conn.execute(
        text(
            "SELECT facility_id, kind, name, ward_id, emergency, official, "
            "ST_X(geometry) AS lon, ST_Y(geometry) AS lat FROM facilities "
            "WHERE (CAST(:kind AS text) IS NULL OR kind = :kind "
            "  OR (:kind = 'shelter' AND kind <> 'hospital')) "
            "AND (CAST(:ward_id AS text) IS NULL OR ward_id = :ward_id) ORDER BY facility_id"
        ),
        {"kind": kind, "ward_id": ward_id},
    ).mappings()
    features = []
    for r in rows:
        props = {k: r[k] for k in r if k not in ("lon", "lat")}
        props["group"] = "hospital" if r["kind"] == "hospital" else "shelter"
        point = {"type": "Point", "coordinates": [round(r["lon"], 6), round(r["lat"], 6)]}
        features.append({"type": "Feature", "geometry": point, "properties": props})
    return {
        "type": "FeatureCollection",
        "features": features,
        "note": "Shelter candidates are schools, community centres and assembly points from "
        "OpenStreetMap, not designated shelters.",
    }


class AlertsAnswer(BaseModel):
    at: datetime
    alerts: list[Alert]
    waiting: int = 0  # drafts held for an operator at `at`
    warnings: list[str]
    disclaimer: str = DISCLAIMER


def alert_warnings(alerts: list[Alert]) -> list[str]:
    out = []
    if any(a.is_test for a in alerts):
        out.append("TEST alerts: produced by a prototype from demo or hindcast runs.")
    red = sorted(a.ward_id for a in alerts if a.severity == Severity.RED)
    if red:
        out.append(f"Red alerts: {', '.join(red)}.")
    return out


@app.get("/v1/alerts", response_model=AlertsAnswer)
def alerts_active(
    conn: Conn,
    hazard: Hazard | None = None,
    ward_id: str | None = None,
    at: datetime | None = None,
):
    """Alerts in force at `at` (default now): the latest message of each alert sent by then,
    unless it is a cancel or has expired."""
    at = at or datetime.now(UTC)
    if at.tzinfo is None:
        at = at.replace(tzinfo=UTC)
    if not has_table(conn, "alert_messages"):
        return AlertsAnswer(at=at, alerts=[], warnings=[])
    rows = conn.execute(
        text(
            """
            SELECT DISTINCT ON (alert_id) body, message_type, expires_at
            FROM alert_messages
            WHERE status = 'issued' AND issued_at <= :at
              AND (CAST(:hazard AS text) IS NULL OR hazard = :hazard)
              AND (CAST(:ward_id AS text) IS NULL OR ward_id = :ward_id)
            ORDER BY alert_id, sequence DESC
            """
        ),
        {"at": at, "hazard": hazard.value if hazard else None, "ward_id": ward_id},
    ).mappings()
    alerts = [
        Alert(**json.loads(r["body"]))
        for r in rows
        if r["message_type"] != "cancel" and r["expires_at"] > at
    ]
    alerts.sort(key=lambda a: (a.hazard, a.ward_id))
    waiting = conn.execute(
        text(
            "SELECT count(*) FROM alert_messages WHERE reason IS NOT NULL "
            "AND (closed_at IS NULL OR closed_at > :at) "
            "AND created_at <= :at AND expires_at > :at "
            "AND (CAST(:hazard AS text) IS NULL OR hazard = :hazard) "
            "AND (CAST(:ward_id AS text) IS NULL OR ward_id = :ward_id)"
        ),
        {"at": at, "hazard": hazard.value if hazard else None, "ward_id": ward_id},
    ).scalar()
    return AlertsAnswer(at=at, alerts=alerts, waiting=waiting, warnings=alert_warnings(alerts))


@app.get("/v1/alert-keys")
def alert_keys(conn: Conn):
    if not has_table(conn, "alert_keys"):
        return []
    rows = conn.execute(
        text(
            "SELECT key_id, public_key, created_at, retired_at FROM alert_keys ORDER BY created_at"
        )
    ).mappings()
    return [dict(r, algorithm="Ed25519") for r in rows]


@app.get("/v1/alerts/{alert_id}")
def alert_history(conn: Conn, alert_id: str):
    found = messages(conn, alert_id) if has_table(conn, "alert_messages") else []
    if not found:
        raise HTTPException(404, f"no alert {alert_id}")
    return {"alert_id": alert_id, "messages": found, "disclaimer": DISCLAIMER}


@app.get("/v1/alerts/{alert_id}/cap")
def alert_cap(conn: Conn, alert_id: str, sequence: int | None = Query(None, ge=1)):
    if not has_table(conn, "alert_messages"):
        raise HTTPException(404, f"no alert {alert_id}")
    try:
        xml = cap_xml(conn, alert_id, sequence)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    return Response(xml, media_type="application/xml")


# --- Alert text, cards and voice (Stage 16) -------------------------------------------------

Lang = Annotated[str, Query(pattern="^(en|hi|mr)$", description="en, hi or mr")]
Seq = Annotated[int | None, Query(ge=1, description="default: the latest message")]


def _message(conn: Connection, alert_id: str, sequence: int | None) -> Alert:
    history = messages(conn, alert_id) if has_table(conn, "alert_messages") else []
    chosen = [m for m in history if sequence in (None, m.sequence)]
    if not chosen:
        raise HTTPException(404, f"no alert message {alert_id} {sequence or ''}".strip())
    return chosen[-1]


def _rendered(alert: Alert, lang: str) -> AlertText:
    try:
        return render.render(alert, lang)
    except render.UnreviewedLanguage as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.get("/v1/languages")
def languages():
    out = []
    for lang in render.LANGUAGES:
        reviewed, status = render.review_status(lang)
        out.append(
            {
                "code": lang,
                "name": render.templates(lang)["language"]["name"],
                "reviewed": reviewed,
                "status": status,
                "source": lang == render.SOURCE,
                "template_sha256": render.sha256(lang),
                "voice": render.voice_model(lang),
            }
        )
    return {"languages": out, "voice_installed": voice.available()}


@app.get("/v1/guidance")
def guidance(lang: Lang = "en"):
    """What to do at each level, from the alert templates (Stage 16): the same words an alert
    would carry, so the map can show them for a ward even before any alert is sent. Landslide
    has no alert templates yet, so it has no advice here."""
    from alerts.engine import ACTION

    t = render.templates(lang)
    advice: dict = {}
    for (hazard, level), code in ACTION.items():
        advice.setdefault(hazard.value, {})[level.value] = t["actions"][code]["text"]
    areas = render.wards()["areas"]
    places = {
        ward: {"label": render.place(ward, lang), "area": names[lang]}
        for ward, names in areas.items()
    }
    return {
        "lang": lang,
        "places": places,  # ward id -> "K/West (Andheri West)" and its best-known area
        "reviewed": render.is_reviewed(lang),
        "levels": t["levels"],
        "events": t["events"],
        "advice": advice,
        "emergency": t["text"]["emergency"],
        "official": t["text"]["official"],
        "unreviewed": None if render.is_reviewed(lang) else t["text"]["unreviewed"],
    }


@app.get("/v1/alerts/{alert_id}/text", response_model=AlertText)
def alert_text(conn: Conn, alert_id: str, lang: Lang = "en", sequence: Seq = None):
    return _rendered(_message(conn, alert_id, sequence), lang)


@app.get("/v1/alerts/{alert_id}/card.svg")
def alert_card(conn: Conn, alert_id: str, lang: Lang = "en", sequence: Seq = None):
    alert = _message(conn, alert_id, sequence)
    return Response(card.svg(alert, _rendered(alert, lang)), media_type="image/svg+xml")


@app.get("/v1/alerts/{alert_id}/audio.wav")
def alert_audio(conn: Conn, alert_id: str, lang: Lang = "en", sequence: Seq = None):
    """The spoken message. The first request for a text makes the audio (a few seconds; the
    first ever downloads the voice, about 145 MB); later ones are read from disk."""
    text_ = _rendered(_message(conn, alert_id, sequence), lang)
    if not voice.available():
        raise HTTPException(503, "voice not installed: torch and transformers are missing")
    try:
        path = voice.speak(text_.speech, lang, render.voice_model(lang))
    except OSError as exc:  # no network and the voice not downloaded yet
        raise HTTPException(503, f"voice not available: {exc}") from exc
    return FileResponse(
        path,
        media_type="audio/wav",
        filename=f"{alert_id}-{lang}.wav",
        content_disposition_type="inline",
    )


# --- Assistant (Stage 17) -------------------------------------------------------------------


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    lang: str | None = Field(None, pattern="^(en|hi|mr|auto)$")


def route_fetch(conn: Connection):
    """The assistant's view of this API: the same route functions the map calls."""

    def fetch(path: str, params: dict) -> dict | None:
        parts = path.strip("/").split("/")
        hazard = Hazard(params.get("hazard", "flood"))
        try:
            if parts[:2] == ["v1", "wards"] and len(parts) == 4 and parts[3] == "risk":
                return ward_risk(conn, parts[2], None, hazard).model_dump(mode="json")
            if parts[:2] == ["v1", "wards"] and len(parts) == 4 and parts[3] == "impact":
                return ward_impact(conn, parts[2], None, hazard)
            if path == "/v1/alerts":
                return alerts_active(conn, None, params.get("ward_id"), None).model_dump(
                    mode="json"
                )
            if path == "/v1/official-alerts":
                body = official_alerts(conn, None, params.get("ward_id"), 5)
                return body.model_dump(mode="json")
        except HTTPException as exc:
            if exc.status_code == 404:
                return None
            raise
        raise ValueError(f"the assistant asked for {path}, which it may not use")

    return fetch


def _ask(conn: Connection, question: str, lang: str | None) -> AssistantAnswer:
    from assistant import answer as assistant

    return assistant.answer(question, route_fetch(conn), conn, lang=lang)


@app.get("/v1/ask", response_model=AssistantAnswer)
def ask(
    conn: Conn,
    q: str = Query(..., min_length=1, max_length=500),
    lang: str | None = Query(None, pattern="^(en|hi|mr|auto)$"),
):
    return _ask(conn, q, lang)


@app.post("/v1/ask", response_model=AssistantAnswer)
def ask_post(conn: Conn, body: Question):
    return _ask(conn, body.question, body.lang)


# --- Delivery (Stage 18) --------------------------------------------------------------------


class PushSubscribe(BaseModel):
    subscription: dict  # what the browser's pushManager.subscribe() returned
    wards: list[str] = Field(min_length=1, max_length=24)
    lang: str = Field("en", pattern="^(en|hi|mr)$")
    consent: bool


class PushEnd(BaseModel):
    endpoint: str = Field(min_length=1, max_length=1000)


class DeviceRegister(BaseModel):
    """The phone app (Stage 37): its Firebase registration token and the wards it watches."""

    token: str = Field(min_length=100, max_length=4096)
    wards: list[str] = Field(min_length=1, max_length=24)
    lang: str = Field("en", pattern="^(en|hi|mr)$")
    consent: bool
    test: bool = True  # take TEST alerts (every alert is TEST until an operator runs it live)


class DeviceEnd(BaseModel):
    token: str = Field(min_length=100, max_length=4096)


@app.get("/v1/push/key")
def push_key(conn: Conn):
    """The VAPID public key a browser needs to subscribe to web push."""
    row = None
    if has_table(conn, "delivery_keys"):
        row = conn.execute(
            text("SELECT public_key FROM delivery_keys WHERE name = 'vapid'")
        ).first()
    if row is None:
        raise HTTPException(503, "web push is not set up: python -m delivery.keys --new")
    return {"public_key": row.public_key}


@app.post("/v1/push/subscribe")
def push_subscribe(body: PushSubscribe):
    """Store a browser's push subscription for some wards, sealed: this process can store the
    address but not read it back."""
    from delivery import subscribers as subs

    try:
        with SessionLocal.begin() as session:
            row = subs.subscribe(
                session, "webpush", body.subscription, body.wards, body.lang, body.consent
            )
            return {
                "subscriber_id": row.id,
                "wards": row.wards.split(","),
                "lang": row.language,
                "push_service": row.hint,
            }
    except subs.Refused as exc:
        raise HTTPException(422, f"needs {exc}") from exc


@app.post("/v1/push/unsubscribe")
def push_unsubscribe(body: PushEnd):
    from delivery import subscribers as subs

    with SessionLocal.begin() as session:
        return {"ended": subs.unsubscribe(session, "webpush", body.endpoint)}


@app.post("/v1/devices/register")
def device_register(body: DeviceRegister):
    """Store the app's Firebase token for some wards, sealed like every contact (Stage 18):
    this process can store it but not read it back. Alerts then reach the phone as signed data
    messages that the app checks itself (Stage 37)."""
    from delivery import subscribers as subs

    try:
        with SessionLocal.begin() as session:
            row = subs.subscribe(session, "fcm", {"token": body.token}, body.wards, body.lang,
                                 body.consent, test=body.test)  # fmt: skip
            return {"subscriber_id": row.id, "wards": row.wards.split(","), "lang": row.language,
                    "test": row.test}  # fmt: skip
    except subs.Refused as exc:
        raise HTTPException(422, f"needs {exc}") from exc


@app.post("/v1/devices/unregister")
def device_unregister(body: DeviceEnd):
    from delivery import subscribers as subs

    with SessionLocal.begin() as session:
        return {"ended": subs.unsubscribe(session, "fcm", body.token)}


# --- Stage 40: check-ins after an alert (opt-in; status/checkins.py) -----------------------------


class CheckinRegister(BaseModel):
    wards: list[str] = Field(min_length=1, max_length=24)
    lang: str = Field("en", pattern="^(en|hi|mr)$")
    consent: bool
    test: bool = True
    sms: str | None = Field(None, max_length=20)  # optional: texted if the app misses an alert


class CheckinDevice(BaseModel):
    device_id: str = Field(min_length=16, max_length=32)
    secret: str = Field(min_length=20, max_length=100)


class CheckinReceipt(CheckinDevice):
    alert_id: str = Field(min_length=1, max_length=40)
    sequence: int = Field(ge=1)
    via: str = Field("push", pattern="^(push|pull)$")


class CheckinStatus(CheckinDevice):
    alert_id: str = Field(min_length=1, max_length=40)
    status: str = Field(pattern="^(safe|help)$")
    cell: str | None = Field(None, min_length=15, max_length=16)  # sent with "help" only


def _checkin(call):
    from status import checkins

    try:
        with SessionLocal.begin() as session:
            return call(session, checkins)
    except checkins.Refused as exc:
        raise HTTPException(422, f"needs {exc}") from exc


@app.post("/v1/checkin/register")
def checkin_register(body: CheckinRegister):
    """Turn on check-ins for this phone: a device id and a secret, shown once. With a number,
    that number is texted if the app does not confirm an orange or red alert in time."""
    return _checkin(lambda s, c: c.register(s, body.wards, body.lang, body.consent, body.test,
                                            datetime.now(UTC), body.sms))  # fmt: skip


@app.post("/v1/checkin/receipt")
def checkin_receipt(body: CheckinReceipt):
    """The app accepted this alert message (after its own signature check)."""
    new = _checkin(lambda s, c: c.receipt(s, body.device_id, body.secret, body.alert_id,
                                          body.sequence, body.via, datetime.now(UTC)))  # fmt: skip
    return {"stored": new}


@app.post("/v1/checkin/status")
def checkin_status(body: CheckinStatus):
    """Safe or need help, for an alert of this phone's wards."""
    now = datetime.now(UTC)
    return _checkin(
        lambda s, c: c.app_status(
            s, body.device_id, body.secret, body.alert_id, body.status, now, body.cell
        )
    )


@app.post("/v1/checkin/unregister")
def checkin_unregister(body: CheckinDevice):
    return {"ended": _checkin(lambda s, c: c.unregister(s, body.device_id, body.secret))}


@app.get("/v1/feed/cap.atom")
def cap_feed(conn: Conn, request: Request, limit: int = Query(50, ge=1, le=200)):
    """Atom feed of signed alert messages, newest first, each linking to its CAP 1.2 file, as
    SACHET publishes its own (Stage 14). Other alerting systems can poll it."""
    from xml.etree import ElementTree as ET

    atom = "http://www.w3.org/2005/Atom"
    ET.register_namespace("", atom)
    base = str(request.base_url)
    rows = []
    if has_table(conn, "alert_messages"):
        rows = conn.execute(
            text(
                "SELECT body, issued_at FROM alert_messages WHERE status = 'issued' "
                "ORDER BY issued_at DESC, alert_id, sequence DESC LIMIT :n"
            ),
            {"n": limit},
        ).all()
    feed = ET.Element(f"{{{atom}}}feed")

    def sub(parent, tag, value=None, **attrs):
        el = ET.SubElement(parent, f"{{{atom}}}{tag}", attrs)
        if value is not None:
            el.text = value
        return el

    sub(feed, "id", "urn:hazardlens:cap-feed")
    sub(feed, "title", "HazardLens alerts (decision-support prototype)")
    updated = rows[0].issued_at if rows else datetime.now(UTC)
    sub(feed, "updated", updated.astimezone(UTC).isoformat())
    sub(feed, "link", rel="self", href=f"{base}v1/feed/cap.atom")
    sub(sub(feed, "author"), "name", "HazardLens")
    for row in rows:
        alert = Alert(**json.loads(row.body))
        words = render.render(alert, render.SOURCE)
        entry = sub(feed, "entry")
        sub(entry, "id", f"urn:hazardlens:{alert.alert_id}:{alert.sequence}")
        sub(entry, "title", ("TEST. " if alert.is_test else "") + words.headline)
        sub(entry, "updated", alert.issued_at.astimezone(UTC).isoformat())
        sub(entry, "summary", " ".join(x for x in (words.until, words.instruction) if x))
        sub(
            entry,
            "link",
            rel="alternate",
            type="application/xml",
            href=f"{base}v1/alerts/{alert.alert_id}/cap?sequence={alert.sequence}",
        )
    xml = ET.tostring(feed, encoding="unicode", xml_declaration=True)
    return Response(xml, media_type="application/atom+xml")


@app.get("/v1/deliveries")
def deliveries(conn: Conn, alert_id: str | None = None, limit: int = Query(50, ge=1, le=500)):
    """The delivery log by channel: counts by status and the latest deliveries. Subscribers
    appear by id only, never by contact."""
    if not has_table(conn, "deliveries"):
        return {"by_channel": {}, "deliveries": []}
    params = {"a": alert_id, "n": limit}
    where = "WHERE (CAST(:a AS text) IS NULL OR alert_id = :a)"
    by_channel: dict = {}
    for channel, status, n in conn.execute(
        text(f"SELECT channel, status, count(*) FROM deliveries {where} GROUP BY 1, 2"), params
    ):
        by_channel.setdefault(channel, {})[status] = n
    rows = conn.execute(
        text(
            "SELECT alert_id, sequence, message_type, channel, subscriber_id, language, status, "
            f"reason, attempts, detail, sent_at FROM deliveries {where} "
            "ORDER BY created_at DESC, id DESC LIMIT :n"
        ),
        params,
    ).mappings()
    return {"by_channel": by_channel, "deliveries": [dict(r) for r in rows]}


# --- Citizen reports (Stage 19) -------------------------------------------------------------


@app.post("/v1/reports", response_model=CitizenReport)
def report_submit(
    lat: Annotated[float, Form(ge=-90, le=90)],
    lon: Annotated[float, Form(ge=-180, le=180)],
    flooding: Annotated[bool, Form()],
    x_device_token: Annotated[str, Header(min_length=16, max_length=64)],
    water_level_cm: Annotated[int | None, Form(ge=0, le=300)] = None,
    note: Annotated[str | None, Form(max_length=500)] = None,
    observed_at: Annotated[datetime | None, Form()] = None,
    lang: Annotated[str, Form(pattern="^(en|hi|mr)$")] = "en",
    photo: Annotated[UploadFile | None, File()] = None,
):
    """Report flooding (with an optional water level, note and photo) or no flooding at a
    place. The photo is re-encoded without its metadata; the report is scored and waits for a
    person to validate it."""
    from reports import intake, photos

    data = None
    if photo is not None and photo.filename:
        data = photo.file.read(photos.MAX_BYTES + 1)  # one byte more shows it was too big
    if observed_at is not None and observed_at.tzinfo is None:
        observed_at = observed_at.replace(tzinfo=UTC)
    sub = intake.Submission(
        lat=lat,
        lon=lon,
        flooding=flooding,
        device_token=x_device_token,
        observed_at=observed_at,
        water_level_cm=water_level_cm,
        text=note,
        language=lang,
        photo=data,
    )
    try:
        with SessionLocal.begin() as session:
            row = intake.submit(session, sub)
            return CitizenReport(
                report_id=row.id,
                ts=row.observed_at,
                lat=row.lat,
                lon=row.lon,
                ward_id=row.ward_id,
                flooding=row.flooding,
                water_level_cm=row.water_level_cm,
                text=row.text,
                validation_score=row.score,
                has_photo=row.photo is not None,
                score_parts=json.loads(row.score_parts),
            )
    except intake.TooMany as exc:
        raise HTTPException(429, str(exc)) from exc
    except (intake.Refused, photos.BadPhoto) as exc:
        raise HTTPException(422, f"needs {exc}") from exc


@app.get("/v1/reports")
def reports_list(
    conn: Conn,
    hours: int = Query(24, ge=1, le=24 * 30),
    ward_id: str | None = None,
):
    """Recent reports as GeoJSON for the map: place rounded to about 100 m, no note, no photo,
    no device. Rejected reports are left out."""
    if not has_table(conn, "citizen_reports"):
        return {"type": "FeatureCollection", "features": []}
    rows = conn.execute(
        text(
            "SELECT id, observed_at, lat, lon, ward_id, flooding, water_level_cm, score, status, "
            "is_test, photo IS NOT NULL AS has_photo FROM citizen_reports "
            "WHERE status <> 'rejected' AND observed_at > :since "
            "AND (CAST(:w AS text) IS NULL OR ward_id = :w) ORDER BY observed_at DESC LIMIT 500"
        ),
        {"since": datetime.now(UTC) - timedelta(hours=hours), "w": ward_id},
    ).mappings()
    features = []
    for r in rows:
        props = {k: r[k] for k in r if k not in ("lat", "lon", "id")}
        props["report_id"], props["observed_at"] = r["id"], r["observed_at"].isoformat()
        point = {"type": "Point", "coordinates": [round(r["lon"], 3), round(r["lat"], 3)]}
        features.append({"type": "Feature", "geometry": point, "properties": props})
    return {"type": "FeatureCollection", "features": features}


# --- Official alerts (Stage 14) -------------------------------------------------------------

OFFICIAL_STALE_MINUTES = 60  # polled every 15 minutes
OFFICIAL_COLOUR = {"Extreme": "red", "Severe": "orange", "Moderate": "yellow", "Minor": "green"}
OFFICIAL_FIELDS = (
    "a.identifier, a.agency, a.sender, a.sent, a.status, a.msg_type, a.event, a.category, "
    "a.severity, a.urgency, a.certainty, a.effective, a.onset, a.expires, a.headline, "
    "a.headline_local, a.language_local, a.instruction, a.area_desc, a.link, a.match, "
    "a.superseded_by, coalesce(array_agg(w.ward_id ORDER BY w.ward_id) "
    "FILTER (WHERE w.ward_id IS NOT NULL), '{}') AS wards"
)


class OfficialAlertOut(BaseModel):
    identifier: str
    agency: str | None
    sender: str | None
    sent: datetime
    status: str
    msg_type: str
    event: str | None
    category: str | None
    severity: str | None
    colour: str | None  # CAP severity as a map colour (display only)
    urgency: str | None
    certainty: str | None
    effective: datetime | None
    onset: datetime | None
    expires: datetime | None
    headline: str | None
    headline_local: str | None
    language_local: str | None
    instruction: str | None
    area_desc: str | None
    link: str | None
    match: str
    superseded_by: str | None
    wards: list[str]


class OfficialAnswer(BaseModel):
    at: datetime
    last_fetch: datetime | None  # newest successful poll of the feed
    alerts: list[OfficialAlertOut]  # in force at `at` for the 24 wards
    recent: list[OfficialAlertOut]  # newest from Maharashtra, in force or not, for context
    warnings: list[str]
    source: str = (
        "SACHET, NDMA's Common Alerting Protocol platform (sachet.ndma.gov.in). Shown as "
        "published; HazardLens does not change official alerts."
    )


def official_warnings(last_fetch: datetime | None, at: datetime, now: datetime) -> list[str]:
    if last_fetch is None:
        return ["Official feed not fetched yet. Run: python -m pipelines.sources.sachet"]
    out = []
    age = minutes_between(last_fetch, now)
    if age > OFFICIAL_STALE_MINUTES:
        out.append(f"Official feed last checked {describe_age(age)} ago.")
    if at < last_fetch - timedelta(minutes=1) and at < now - timedelta(minutes=1):
        out.append("Official alerts are shown as stored at that time; SACHET keeps no archive.")
    return out


def _official(row) -> OfficialAlertOut:
    return OfficialAlertOut(**row, colour=OFFICIAL_COLOUR.get(row["severity"] or ""))


@app.get("/v1/official-alerts", response_model=OfficialAnswer)
def official_alerts(
    conn: Conn, at: datetime | None = None, ward_id: str | None = None, recent: int = 5
):
    """Official alerts in force at `at` (default now) for the 24 wards: status Actual, sent by
    then, not expired, not a Cancel, and not replaced by a message sent by then."""
    now = datetime.now(UTC)
    at = at or now
    if at.tzinfo is None:
        at = at.replace(tzinfo=UTC)
    if not has_table(conn, "official_alerts"):
        return OfficialAnswer(
            at=at, last_fetch=None, alerts=[], recent=[], warnings=official_warnings(None, at, now)
        )
    last_fetch = conn.execute(
        text("SELECT max(fetched_at) FROM official_feed_fetches WHERE ok")
    ).scalar()
    active = conn.execute(
        text(
            f"""
            SELECT {OFFICIAL_FIELDS}
            FROM official_alerts a
            JOIN official_alert_wards w ON w.identifier = a.identifier
            LEFT JOIN official_alerts s ON s.identifier = a.superseded_by
            WHERE a.status = 'Actual' AND a.msg_type <> 'Cancel'
              AND a.sent <= :at AND coalesce(a.expires, a.sent + interval '1 day') > :at
              AND (s.identifier IS NULL OR s.sent > :at)
              AND (CAST(:ward_id AS text) IS NULL OR EXISTS (
                    SELECT 1 FROM official_alert_wards x
                    WHERE x.identifier = a.identifier AND x.ward_id = :ward_id))
            GROUP BY a.identifier
            ORDER BY a.sent DESC
            """
        ),
        {"at": at, "ward_id": ward_id},
    ).mappings()
    latest = conn.execute(
        text(
            f"""
            SELECT {OFFICIAL_FIELDS}
            FROM official_alerts a LEFT JOIN official_alert_wards w ON w.identifier = a.identifier
            WHERE a.feed = 'maharashtra' AND a.sent <= :at
            GROUP BY a.identifier ORDER BY a.sent DESC LIMIT :n
            """
        ),
        {"at": at, "n": max(0, min(recent, 50))},
    ).mappings()
    alerts = [_official(r) for r in active]
    warnings = official_warnings(last_fetch, at, now)
    return OfficialAnswer(
        at=at,
        last_fetch=last_fetch,
        alerts=alerts,
        recent=[_official(r) for r in latest],
        warnings=warnings,
    )


app.include_router(regions_view.router)  # region packs and their replays (read-only)
app.include_router(safe_places_view.router)  # Stage 34 safe places (read-only)
app.include_router(routes_view.router)  # Stage 35 routes and signed route packs (read-only)
app.include_router(command_view.router)  # Stage 41 command center (read-only, TEST)

if WEB_DIST.exists():  # the built map (cd web && npm run build); mounted last so /v1 wins
    app.mount("/", StaticFiles(directory=WEB_DIST, html=True), name="web")

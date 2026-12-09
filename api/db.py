"""Database tables and engine. Tables are added stage by stage."""

from datetime import datetime
from pathlib import Path

from geoalchemy2 import Geometry
from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    create_engine,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from api.config import settings

engine = create_engine(settings.database_url, pool_pre_ping=True)
SessionLocal = sessionmaker(engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


class Ward(Base):
    __tablename__ = "wards"

    ward_id: Mapped[str] = mapped_column(String(8), primary_key=True)  # e.g. "A", "F-N"
    name: Mapped[str] = mapped_column(String(64))  # official name, e.g. "F/N"
    geometry = mapped_column(Geometry("MULTIPOLYGON", srid=4326), nullable=False)
    population: Mapped[int | None] = mapped_column(Integer)  # filled in Stage 12
    vulnerability_index: Mapped[float | None] = mapped_column(Float)  # filled in Stage 12


class RiskRun(Base):
    """One run of a risk model over all wards (Stage 6). The ward rows share its run_id."""

    __tablename__ = "risk_runs"

    run_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    data_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))  # newest input data
    rain_source: Mapped[str] = mapped_column(String(32))  # "observed" or "forecast"
    model: Mapped[str] = mapped_column(String(64))
    is_test: Mapped[bool] = mapped_column(Boolean, default=True)  # hindcasts and demos: TEST
    note: Mapped[str | None] = mapped_column(String(500))


class WardRiskRow(Base):
    __tablename__ = "ward_risk"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ward_id: Mapped[str] = mapped_column(ForeignKey("wards.ward_id"), index=True)
    hazard: Mapped[str] = mapped_column(String(16), index=True)
    valid_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    valid_to: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    probability: Mapped[float] = mapped_column(Float)
    severity: Mapped[str] = mapped_column(String(8))
    trust: Mapped[str] = mapped_column(String(8))
    run_id: Mapped[str] = mapped_column(
        ForeignKey("risk_runs.run_id", ondelete="CASCADE"), index=True
    )
    data_age_minutes: Mapped[int | None] = mapped_column(Integer)
    degraded: Mapped[bool] = mapped_column(Boolean, default=False)
    value: Mapped[float | None] = mapped_column(Float)  # Stage 9: e.g. apparent temperature
    unit: Mapped[str | None] = mapped_column(String(16))


class WardStatic(Base):
    """Static features per ward, written by pipelines/static.py (Stage 3)."""

    __tablename__ = "ward_static"

    ward_id: Mapped[str] = mapped_column(ForeignKey("wards.ward_id"), primary_key=True)
    area_km2: Mapped[float] = mapped_column(Float)
    elevation_mean_m: Mapped[float] = mapped_column(Float)
    elevation_p10_m: Mapped[float] = mapped_column(Float)
    low_lying_frac: Mapped[float] = mapped_column(Float)  # share of the ward below 5 m
    slope_mean_deg: Mapped[float] = mapped_column(Float)
    drain_distance_mean_m: Mapped[float | None] = mapped_column(Float)
    drain_km_per_km2: Mapped[float] = mapped_column(Float)
    built_up_frac: Mapped[float] = mapped_column(Float)
    green_frac: Mapped[float] = mapped_column(Float)
    water_frac: Mapped[float] = mapped_column(Float)
    wetland_frac: Mapped[float] = mapped_column(Float)


class WardVulnerability(Base):
    """Population, access and vulnerability per ward, written by models/impact.py (Stage 12)."""

    __tablename__ = "ward_vulnerability"

    ward_id: Mapped[str] = mapped_column(ForeignKey("wards.ward_id"), primary_key=True)
    population: Mapped[int] = mapped_column(Integer)
    area_km2: Mapped[float] = mapped_column(Float)
    density_per_km2: Mapped[float] = mapped_column(Float)
    low_lying_pop: Mapped[int] = mapped_column(Integer)  # people on land below 5 m
    low_lying_share: Mapped[float] = mapped_column(Float)
    hillside_pop: Mapped[int | None] = mapped_column(Integer)  # on or below a hillside (Stage 15)
    hillside_share: Mapped[float | None] = mapped_column(Float)
    shelter_km: Mapped[float] = mapped_column(Float)  # mean road distance, weighted by people
    hospital_km: Mapped[float] = mapped_column(Float)
    shelter_far_share: Mapped[float] = mapped_column(Float)  # share over 1 km from a shelter
    hospital_far_share: Mapped[float] = mapped_column(Float)  # share over 2 km from a hospital
    vulnerability_index: Mapped[float] = mapped_column(Float)  # mean of ranks, 0..1
    built_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Facility(Base):
    """Hospitals and shelter candidates from OpenStreetMap, or an official shelter list."""

    __tablename__ = "facilities"

    facility_id: Mapped[str] = mapped_column(String(40), primary_key=True)  # e.g. osm-way-123
    kind: Mapped[str] = mapped_column(String(24), index=True)  # hospital, school, ...
    name: Mapped[str | None] = mapped_column(String(200))
    ward_id: Mapped[str | None] = mapped_column(ForeignKey("wards.ward_id"), index=True)
    emergency: Mapped[bool] = mapped_column(Boolean, default=False)  # OSM emergency=yes
    official: Mapped[bool] = mapped_column(Boolean, default=False)  # from an official list
    geometry = mapped_column(Geometry("POINT", srid=4326), nullable=False)


class WardRoute(Base):
    """Road route from a ward to its nearest shelter candidate or hospital for one run (or
    run_id 'baseline': no roads avoided). Not linked to risk_runs so the baseline fits."""

    __tablename__ = "ward_route"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(64), index=True)
    ward_id: Mapped[str] = mapped_column(ForeignKey("wards.ward_id"), index=True)
    kind: Mapped[str] = mapped_column(String(16))  # shelter or hospital
    facility_id: Mapped[str | None] = mapped_column(String(40))
    facility_name: Mapped[str | None] = mapped_column(String(200))
    distance_m: Mapped[float | None] = mapped_column(Float)  # None: no safe route
    baseline_m: Mapped[float | None] = mapped_column(Float)  # same trip avoiding nothing
    status: Mapped[str] = mapped_column(String(16))
    avoided_km: Mapped[float] = mapped_column(Float, default=0.0)  # road avoided in the ward
    people_cut_off: Mapped[int] = mapped_column(Integer, default=0)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    geometry = mapped_column(Geometry("LINESTRING", srid=4326), nullable=True)


class AlertKey(Base):
    """Public half of each alert signing key (Stage 13). The private half never enters the
    database or the API process."""

    __tablename__ = "alert_keys"

    key_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    public_key: Mapped[str] = mapped_column(String(64))  # raw 32 bytes, base64
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AlertMessage(Base):
    """One message of one alert (Stage 13): issued and signed, or a draft waiting for an
    operator. `body` is the exact signed JSON that receivers get."""

    __tablename__ = "alert_messages"
    __table_args__ = (
        Index(
            "alert_messages_issued_seq",
            "alert_id",
            "sequence",
            unique=True,
            postgresql_where=text("status = 'issued'"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    alert_id: Mapped[str] = mapped_column(String(40), index=True)
    sequence: Mapped[int] = mapped_column(Integer)
    message_type: Mapped[str] = mapped_column(String(8))
    hazard: Mapped[str] = mapped_column(String(16), index=True)
    ward_id: Mapped[str] = mapped_column(ForeignKey("wards.ward_id"), index=True)
    severity: Mapped[str] = mapped_column(String(8))
    trust: Mapped[str] = mapped_column(String(8))
    action_code: Mapped[str] = mapped_column(String(32))
    onset: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    is_test: Mapped[bool] = mapped_column(Boolean, default=True)
    run_id: Mapped[str | None] = mapped_column(String(64))
    # issued, pending (needs an operator), superseded, withdrawn, rejected, expired
    status: Mapped[str] = mapped_column(String(12), index=True)
    reason: Mapped[str | None] = mapped_column(String(300))  # why it needs or got approval
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # left pending
    issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_by: Mapped[str | None] = mapped_column(String(64))
    key_id: Mapped[str | None] = mapped_column(String(32))
    signature: Mapped[str | None] = mapped_column(String(128))
    body: Mapped[str | None] = mapped_column(Text)


class Operator(Base):
    """A person who may approve red alerts (Stage 13): password and a TOTP authenticator."""

    __tablename__ = "operators"

    name: Mapped[str] = mapped_column(String(64), primary_key=True)
    password_hash: Mapped[str] = mapped_column(String(200))
    totp_secret: Mapped[str] = mapped_column(String(64))
    last_step: Mapped[int] = mapped_column(Integer, default=0)  # a code works only once
    failures: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class OperatorSession(Base):
    """A login to the operator console (Stage 22). Only a hash of the cookie token is kept.
    `verified_at`: the last time the operator gave both factors; sending needs it recent."""

    __tablename__ = "operator_sessions"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    operator: Mapped[str] = mapped_column(ForeignKey("operators.name", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class OperatorAction(Base):
    """Everything done on the operator console, refused attempts included (Stage 22)."""

    __tablename__ = "operator_actions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)  # wall clock
    acting_as: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # hindcast time
    operator: Mapped[str | None] = mapped_column(String(64), index=True)
    action: Mapped[str] = mapped_column(String(16))  # login, logout, approve, reject, cancel
    target: Mapped[str | None] = mapped_column(String(64))  # message id or alert id
    ok: Mapped[bool] = mapped_column(Boolean)
    detail: Mapped[str | None] = mapped_column(String(300))


class AlertTarget(Base):
    """False-alarm target per ward and hazard (Stage 13), and the share of past alerts that no
    flood report confirmed. Over the target, even orange alerts need an operator."""

    __tablename__ = "alert_targets"

    ward_id: Mapped[str] = mapped_column(ForeignKey("wards.ward_id"), primary_key=True)
    hazard: Mapped[str] = mapped_column(String(16), primary_key=True)
    max_false_alarm: Mapped[float] = mapped_column(Float)  # target share of unconfirmed alerts
    alerts: Mapped[int | None] = mapped_column(Integer)  # alert-days in the measured period
    confirmed: Mapped[int | None] = mapped_column(Integer)  # of them, with a flood report
    false_alarm: Mapped[float | None] = mapped_column(Float)  # 1 - confirmed / alerts
    period: Mapped[str | None] = mapped_column(String(64))
    measured_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class OfficialAlert(Base):
    """One CAP message from SACHET, NDMA's alert feed (Stage 14): IMD, the state disaster
    authority, CWC, INCOIS and others. Shown beside HazardLens alerts, never changed."""

    __tablename__ = "official_alerts"

    identifier: Mapped[str] = mapped_column(String(80), primary_key=True)  # CAP identifier
    guid: Mapped[str] = mapped_column(String(40), unique=True)  # SACHET feed item id
    feed: Mapped[str] = mapped_column(String(24))  # maharashtra or india
    agency: Mapped[str | None] = mapped_column(String(80))  # e.g. IMD Mumbai
    sender: Mapped[str | None] = mapped_column(String(120))
    sent: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    status: Mapped[str] = mapped_column(String(12))  # Actual, Exercise, Test, ...
    msg_type: Mapped[str] = mapped_column(String(8))  # Alert, Update, Cancel
    refs: Mapped[str | None] = mapped_column(Text)  # identifiers this one replaces
    superseded_by: Mapped[str | None] = mapped_column(String(80))
    event: Mapped[str | None] = mapped_column(String(120))
    category: Mapped[str | None] = mapped_column(String(40))
    severity: Mapped[str | None] = mapped_column(String(12))
    urgency: Mapped[str | None] = mapped_column(String(12))
    certainty: Mapped[str | None] = mapped_column(String(12))
    effective: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    onset: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    headline: Mapped[str | None] = mapped_column(Text)  # English
    headline_local: Mapped[str | None] = mapped_column(Text)  # Marathi or Hindi, as sent
    language_local: Mapped[str | None] = mapped_column(String(8))
    instruction: Mapped[str | None] = mapped_column(Text)
    area_desc: Mapped[str | None] = mapped_column(Text)
    lgd_codes: Mapped[str | None] = mapped_column(String(400))  # LGD district codes
    link: Mapped[str | None] = mapped_column(String(300))
    match: Mapped[str] = mapped_column(String(12))  # how wards were found: polygon, lgd, none
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    geometry = mapped_column(Geometry("MULTIPOLYGON", srid=4326), nullable=True)


class OfficialAlertWard(Base):
    """Which of the 24 wards an official alert covers, and how much of each."""

    __tablename__ = "official_alert_wards"

    identifier: Mapped[str] = mapped_column(
        ForeignKey("official_alerts.identifier", ondelete="CASCADE"), primary_key=True
    )
    ward_id: Mapped[str] = mapped_column(ForeignKey("wards.ward_id"), primary_key=True)
    share: Mapped[float | None] = mapped_column(Float)  # of the ward's area; None for lgd


class OfficialFeedFetch(Base):
    """One poll of a SACHET feed, so the dashboard can say how fresh the official list is."""

    __tablename__ = "official_feed_fetches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    feed: Mapped[str] = mapped_column(String(24))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    ok: Mapped[bool] = mapped_column(Boolean)
    items: Mapped[int] = mapped_column(Integer, default=0)  # items in the feed
    new: Mapped[int] = mapped_column(Integer, default=0)  # CAP messages stored this time
    error: Mapped[str | None] = mapped_column(String(300))


class DeliveryKey(Base):
    """Public keys of the delivery service (Stage 18): the VAPID key browsers need to accept web
    push, and the key the API seals contact details with. Private halves live in secrets/."""

    __tablename__ = "delivery_keys"

    name: Mapped[str] = mapped_column(String(16), primary_key=True)  # vapid, contact
    public_key: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Subscriber(Base):
    """Someone who asked for alerts on one channel (Stage 18). The phone number or push
    subscription is sealed with the contact key: the API can store it but not read it back;
    only the delivery service can. `hint` is a masked form for people to recognise it by."""

    __tablename__ = "subscribers"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    channel: Mapped[str] = mapped_column(String(12), index=True)  # sms, webpush, telegram
    sealed: Mapped[str] = mapped_column(Text)  # the contact, sealed (delivery/seal.py)
    lookup: Mapped[str] = mapped_column(String(64), unique=True)  # keyed hash of the contact
    hint: Mapped[str] = mapped_column(String(64))  # "+91 •••• 3210", "fcm.googleapis.com"
    wards: Mapped[str] = mapped_column(String(300))  # comma-separated ward ids
    language: Mapped[str] = mapped_column(String(4))
    test: Mapped[bool] = mapped_column(Boolean, default=True)  # accepts TEST alerts
    consent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    ended_reason: Mapped[str | None] = mapped_column(String(100))
    # Stage 40: the app device this SMS subscriber backs up (texted only if that phone does not
    # confirm an alert in time); None for an ordinary subscriber. Added by migration 009.
    fallback_for: Mapped[str | None] = mapped_column(String(32))


class Delivery(Base):
    """One alert message to one subscriber on one channel, or to the public CAP feed
    (subscriber_id empty): the delivery log by channel (Stage 18)."""

    __tablename__ = "deliveries"
    __table_args__ = (
        Index(
            "deliveries_once",
            "alert_id",
            "sequence",
            "channel",
            "subscriber_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    alert_id: Mapped[str] = mapped_column(String(40), index=True)
    sequence: Mapped[int] = mapped_column(Integer)
    message_type: Mapped[str] = mapped_column(String(8))
    channel: Mapped[str] = mapped_column(String(12), index=True)
    subscriber_id: Mapped[str | None] = mapped_column(String(32), index=True)
    language: Mapped[str] = mapped_column(String(4))
    status: Mapped[str] = mapped_column(String(10), index=True)  # sent, failed, skipped
    reason: Mapped[str | None] = mapped_column(String(200))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    detail: Mapped[str | None] = mapped_column(String(300))  # segments, HTTP status, file
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CitizenReportRow(Base):
    """A citizen's report of flooding, or of no flooding, at a place (Stage 19). The photo is
    stored re-encoded without metadata; `device` is a keyed hash of the device token, used for
    rate limits and nothing else. A report is a label for retraining only once a person has
    validated it (status)."""

    __tablename__ = "citizen_reports"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    lat: Mapped[float] = mapped_column(Float)  # 4 decimals, about 11 m
    lon: Mapped[float] = mapped_column(Float)
    ward_id: Mapped[str] = mapped_column(ForeignKey("wards.ward_id"), index=True)
    flooding: Mapped[bool] = mapped_column(Boolean)
    water_level_cm: Mapped[int | None] = mapped_column(Integer)
    text: Mapped[str | None] = mapped_column(String(500))  # not shown publicly
    language: Mapped[str] = mapped_column(String(4))
    photo: Mapped[str | None] = mapped_column(String(80))  # file name in data/reports/photos
    device: Mapped[str] = mapped_column(String(64), index=True)
    score: Mapped[float] = mapped_column(Float)
    score_parts: Mapped[str] = mapped_column(Text)  # JSON: each signal and its weight
    status: Mapped[str] = mapped_column(String(10), index=True)  # pending, validated, rejected
    reviewed_by: Mapped[str | None] = mapped_column(String(64))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    review_note: Mapped[str | None] = mapped_column(String(200))
    is_test: Mapped[bool] = mapped_column(
        Boolean, default=False
    )  # demo reports, never from the API


# Stage 19 added is_test to citizen_reports after the table first existed.
ADD_REPORT_TEST = text(
    "DO $$ BEGIN IF to_regclass('citizen_reports') IS NOT NULL THEN "
    "ALTER TABLE citizen_reports ADD COLUMN IF NOT EXISTS is_test boolean NOT NULL DEFAULT false; "
    "END IF; END $$"
)


# ward_risk was created in Stage 0 without the link to risk_runs; create_all never alters a table.
LINK_RUNS = text(
    """
    DO $$ BEGIN
      IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ward_risk_run_id_fkey') THEN
        ALTER TABLE ward_risk ADD CONSTRAINT ward_risk_run_id_fkey
          FOREIGN KEY (run_id) REFERENCES risk_runs (run_id) ON DELETE CASCADE;
      END IF;
    END $$
    """
)


# Stage 9 added value and unit to ward_risk; add them to a table created before that.
ADD_VALUE = text(
    "ALTER TABLE ward_risk ADD COLUMN IF NOT EXISTS value double precision, "
    "ADD COLUMN IF NOT EXISTS unit varchar(16)"
)


# Stage 14 added closed_at to alert_messages (when a draft stopped waiting).
ADD_CLOSED = text(
    "DO $$ BEGIN IF to_regclass('alert_messages') IS NOT NULL THEN "
    "ALTER TABLE alert_messages ADD COLUMN IF NOT EXISTS closed_at timestamptz; END IF; END $$"
)


# Stage 15 added people on or below hillsides to ward_vulnerability.
ADD_HILLSIDE = text(
    "DO $$ BEGIN IF to_regclass('ward_vulnerability') IS NOT NULL THEN "
    "ALTER TABLE ward_vulnerability ADD COLUMN IF NOT EXISTS hillside_pop integer, "
    "ADD COLUMN IF NOT EXISTS hillside_share double precision; END IF; END $$"
)


MIGRATIONS = Path(__file__).parent / "migrations"
MIGRATION_LOCK = 726026  # pg advisory lock: one process applies migrations at a time


def run_migrations(conn) -> list[str]:
    """Apply the SQL files in api/migrations/ not applied yet, in name order (Stage 26 on).
    Each is recorded in schema_migrations, so running this again is a no-op."""
    conn.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": MIGRATION_LOCK})
    conn.execute(
        text(
            "CREATE TABLE IF NOT EXISTS schema_migrations "
            "(name varchar(128) PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
        )
    )
    done = {row[0] for row in conn.execute(text("SELECT name FROM schema_migrations"))}
    applied = []
    for path in sorted(MIGRATIONS.glob("*.sql")):
        if path.name in done:
            continue
        conn.exec_driver_sql(path.read_text(encoding="utf-8"))
        conn.execute(text("INSERT INTO schema_migrations (name) VALUES (:n)"), {"n": path.name})
        applied.append(path.name)
    return applied


def init_db() -> None:
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS postgis"))
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.execute(LINK_RUNS)
        conn.execute(ADD_VALUE)
        conn.execute(ADD_CLOSED)
        conn.execute(ADD_HILLSIDE)
        conn.execute(ADD_REPORT_TEST)
    with engine.begin() as conn:
        run_migrations(conn)

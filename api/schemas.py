"""Shared contracts between modules. Every module exchanges these, keyed by ward_id.

Change a schema only by bumping SCHEMA_VERSION and telling the other coder.
"""

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, model_validator

SCHEMA_VERSION = "1.6"  # 1.1: WardRisk.value, unit (Stage 9); 1.2: Route, WardImpact; 1.3: Alert
# 1.4: AlertText (Stage 16); 1.5: AssistantAnswer, GuidanceQuote (Stage 17);
# 1.6: CitizenReport.score_parts, has_photo (Stage 19)


class Hazard(StrEnum):
    RAIN = "rain"
    FLOOD = "flood"
    HEAT = "heat"
    LANDSLIDE = "landslide"


class Severity(StrEnum):
    GREEN = "green"
    YELLOW = "yellow"
    ORANGE = "orange"
    RED = "red"


class Trust(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class MessageType(StrEnum):
    ALERT = "alert"
    UPDATE = "update"
    CANCEL = "cancel"


class RouteStatus(StrEnum):
    OK = "ok"
    NO_SAFE_ROUTE = "no_safe_route"  # every way out uses a road avoided in this run


class ReportStatus(StrEnum):
    PENDING = "pending"
    VALIDATED = "validated"
    REJECTED = "rejected"


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: str = SCHEMA_VERSION


class WardRisk(_Base):
    """One hazard estimate for one ward over one validity window."""

    ward_id: str
    hazard: Hazard
    valid_from: datetime
    valid_to: datetime
    probability: float = Field(ge=0, le=1)
    severity: Severity
    trust: Trust
    run_id: str
    data_age_minutes: int | None = Field(default=None, ge=0)
    degraded: bool = False  # true when a fallback (stale data, threshold rules) produced this
    value: float | None = None  # the measured index behind the level, e.g. 38.2 for heat
    unit: str | None = Field(default=None, max_length=16)  # unit of value, e.g. "°C"

    @model_validator(mode="after")
    def _window(self):
        if self.valid_to <= self.valid_from:
            raise ValueError("valid_to must be after valid_from")
        return self


class Route(_Base):
    """Road route from a ward's population-weighted centre to its nearest facility (Stage 12)."""

    ward_id: str
    kind: str = Field(pattern="^(shelter|hospital)$")
    run_id: str  # the risk run whose roads were avoided, or "baseline"
    status: RouteStatus
    facility_id: str | None = None
    facility_name: str | None = None
    distance_m: float | None = Field(default=None, ge=0)  # None when there is no safe route
    baseline_m: float | None = Field(default=None, ge=0)  # the same trip avoiding no roads
    avoided_km: float = Field(default=0, ge=0)  # road kept off in this ward
    people_cut_off: int = Field(default=0, ge=0)  # people who cannot reach one


class WardImpact(_Base):
    """People at risk in one ward for one run (Stage 12)."""

    ward_id: str
    hazard: Hazard
    run_id: str | None
    population: int | None = Field(default=None, ge=0)
    exposed: int | None = Field(default=None, ge=0)  # flood: people on low-lying land
    vulnerability_index: float | None = Field(default=None, ge=0, le=1)
    probability: float | None = Field(default=None, ge=0, le=1)
    severity: Severity | None = None
    people_at_risk: int | None = Field(default=None, ge=0)  # probability x exposed
    impact_score: int | None = Field(default=None, ge=0)  # people at risk x (0.5 + index)
    shelter: Route | None = None
    hospital: Route | None = None


class Alert(_Base):
    """One signed message about one alert. Text is rendered later from approved templates via
    action_code. The messages of an alert share alert_id; sequence counts them from 1 (the first
    alert, then updates, then at most one cancel), so a receiver drops anything not newer than
    what it holds. The signature covers every other field (alerts/keys.py: canonical JSON)."""

    alert_id: str
    key_id: str
    sequence: int = Field(ge=1)
    message_type: MessageType = MessageType.ALERT
    hazard: Hazard
    ward_id: str
    severity: Severity
    issued_at: datetime
    expires_at: datetime
    trust: Trust
    action_code: str
    is_test: bool = True  # demo alerts stay TEST unless an operator says otherwise
    onset: datetime | None = None  # 1.3: start of the risk window the alert is about
    run_id: str | None = None  # 1.3: the risk run behind it
    signature: str | None = None  # Ed25519, added by the alert engine (Stage 13)

    @model_validator(mode="after")
    def _window(self):
        if self.expires_at <= self.issued_at:
            raise ValueError("expires_at must be after issued_at")
        return self


class AlertText(_Base):
    """One alert message in one language, rendered from the templates (Stage 16). The signed
    Alert carries no text; this is what a person reads, hears and sees on the picture card."""

    alert_id: str
    sequence: int = Field(ge=1)
    language: str = Field(pattern="^(en|hi|mr)$")
    cap_language: str  # en-IN, hi-IN, mr-IN
    level_label: str  # "Orange alert", or "Alert ended" for a cancel
    colour: str = Field(pattern="^#[0-9a-f]{6}$")  # the level's colour on the map and card
    event: str  # "Urban flooding"
    place: str  # the ward and its best-known area, "K/West (Andheri West)"
    headline: str
    until: str | None = None  # None for a cancel
    instruction: str
    notes: list[str] = []  # TEST, low trust, unreviewed translation
    footer: list[str] = []  # emergency numbers, "follow official instructions"
    pictograms: list[str] = []  # ids drawn on the card (alerts/card.py)
    captions: list[str] = []  # one per pictogram
    speech: str  # what the voice reads: no digits, numbers in words
    reviewed: bool  # a native speaker signed off this language's templates as they are now
    template_sha256: str  # the templates it was rendered from


class GuidanceQuote(BaseModel):
    """One official guidance passage quoted word for word in an answer (Stage 17)."""

    model_config = ConfigDict(extra="forbid")
    id: str
    language: str
    text: str
    section: str
    page: int
    title: str
    publisher: str
    url: str
    score: float | None = None  # cosine similarity to the question


class AssistantAnswer(_Base):
    """The assistant's answer to one question (Stage 17). `text` is built only from fixed
    templates and API values (risk, shelter, alerts) or quotes official guidance (advice)."""

    question: str
    language: str = Field(pattern="^(en|hi|mr)$")
    intent: str = Field(pattern="^(risk|shelter|alerts|advice|clarify|unknown)$")
    wards: list[str] = []
    places: list[str] = []  # the place names it recognised
    hazard: Hazard | None = None
    day: str | None = None  # today, tomorrow
    text: str
    notes: list[str] = []  # sources, TEST, low trust, prototype disclaimer
    quotes: list[GuidanceQuote] = []
    runs: list[str] = []  # risk runs the answer read


class CitizenReport(_Base):
    """Ground report from a citizen. `flooding=False` is the 'no flooding here' button."""

    report_id: str
    ts: datetime
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    ward_id: str | None = None
    flooding: bool
    water_level_cm: int | None = Field(default=None, ge=0, le=500)
    text: str | None = Field(default=None, max_length=1000)
    photo_uri: str | None = None
    validation_score: float | None = Field(default=None, ge=0, le=1)
    status: ReportStatus = ReportStatus.PENDING
    has_photo: bool = False  # 1.6: photos are kept for reviewers, never served publicly
    score_parts: dict | None = None  # 1.6: each signal of the score, its weight and why

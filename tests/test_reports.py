"""Stage 19: citizen reports are checked, stripped of photo metadata, stored and scored, and
become labels only after a person validates them."""

import io
import json
import secrets as pysecrets
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import delete, text
from sqlalchemy.exc import OperationalError

from alerts import operators
from api import main
from api.db import CitizenReportRow, Operator, SessionLocal, engine
from delivery import keys
from reports import intake, photos, review

DADAR = (19.0178, 72.8426)  # G-N
SEA = (18.95, 72.70)  # Arabian Sea, outside every ward


def jpeg_with_gps(size=(64, 48), orientation=6) -> bytes:
    img = Image.new("RGB", size, "blue")
    exif = Image.Exif()
    exif[0x010F] = "TestCam"
    exif[0x0112] = orientation
    exif[0x8825] = {1: "N", 2: (19.0, 4.0, 30.0), 3: "E", 4: (72.0, 50.0, 0.0)}
    buf = io.BytesIO()
    img.save(buf, "JPEG", exif=exif)
    return buf.getvalue()


# --- Photos ---------------------------------------------------------------------------------


def test_photo_metadata_is_removed_and_the_photo_turned_upright():
    data = jpeg_with_gps()
    assert dict(Image.open(io.BytesIO(data)).getexif().get_ifd(0x8825))  # GPS is there before
    out, width, height = photos.clean(data)
    cleaned = Image.open(io.BytesIO(out))
    assert len(cleaned.getexif()) == 0 and b"Exif" not in out and b"TestCam" not in out
    assert (width, height) == (48, 64)  # orientation 6 applied before the tags were dropped


def test_png_and_webp_are_accepted_and_shrunk():
    for fmt in ("PNG", "WEBP"):
        buf = io.BytesIO()
        Image.new("RGBA", (3200, 1600), (0, 0, 255, 128)).save(buf, fmt)
        out, width, height = photos.clean(buf.getvalue())
        assert (
            Image.open(io.BytesIO(out)).format == "JPEG" and max(width, height) == photos.MAX_SIDE
        )


def test_bad_photos_are_refused():
    with pytest.raises(photos.BadPhoto, match="JPEG, PNG or WebP"):
        photos.clean(b"GIF89a" + b"\0" * 100)
    with pytest.raises(photos.BadPhoto, match="JPEG, PNG or WebP"):
        photos.clean(b"<script>alert(1)</script>")
    with pytest.raises(photos.BadPhoto, match="MB"):
        photos.clean(b"\xff\xd8\xff" + b"\0" * photos.MAX_BYTES)
    with pytest.raises(photos.BadPhoto, match="opens cleanly"):
        photos.clean(b"\xff\xd8\xff\xe0" + b"broken" * 50)
    png = io.BytesIO()
    Image.new("RGB", (8, 8)).save(png, "PNG")
    with pytest.raises(photos.BadPhoto):  # PNG bytes behind a JPEG start
        photos.clean(b"\xff\xd8\xff" + png.getvalue()[3:])


def test_decompression_bombs_are_refused_before_decoding(monkeypatch):
    monkeypatch.setattr(photos, "MAX_PIXELS", 100 * 100)
    buf = io.BytesIO()
    Image.new("RGB", (200, 200)).save(buf, "PNG")
    with pytest.raises(photos.BadPhoto, match="megapixels"):
        photos.clean(buf.getvalue())


# --- Signals ----------------------------------------------------------------------------------


def test_evidence_timeliness_and_distance():
    assert intake.evidence_signal(True, True, 40, True)[0] == pytest.approx(1.0)
    assert intake.evidence_signal(True, False, 250, False)[0] == 0.0  # 2.5 m in a street
    assert intake.evidence_signal(False, False, None, False)[0] == 0.5
    now = datetime(2026, 7, 1, 12, tzinfo=UTC)
    assert intake.timely_signal(now - timedelta(minutes=20), now)[0] == 1.0
    assert intake.timely_signal(now - timedelta(hours=30), now)[0] == 0.1
    assert intake.metres(19.0, 72.8, 19.0045, 72.8) == pytest.approx(500, rel=0.01)
    assert sum(intake.WEIGHTS.values()) == pytest.approx(1.0)


def test_device_tokens():
    if not keys.pepper():
        pytest.skip("no CONTACT_PEPPER: python -m delivery.keys --new")
    a = intake.device_hash("a" * 20)
    assert a == intake.device_hash("a" * 20) and a != intake.device_hash("b" * 20)
    for bad in ("short", "x" * 65, "has spaces in it!!"):
        with pytest.raises(intake.Refused):
            intake.device_hash(bad)


# --- With the database ---------------------------------------------------------------------


@pytest.fixture
def db(tmp_path, monkeypatch):
    try:
        with engine.connect() as conn:
            if not conn.execute(text("SELECT count(*) FROM wards")).scalar():
                pytest.skip("wards not loaded")
    except OperationalError:
        pytest.skip("database not running")
    if not keys.pepper():
        pytest.skip("no CONTACT_PEPPER: python -m delivery.keys --new")
    monkeypatch.setattr(photos, "FOLDER", tmp_path / "photos")
    made = {"tokens": [], "operators": []}

    def token():
        t = pysecrets.token_urlsafe(18)
        made["tokens"].append(intake.device_hash(t))
        return t

    made["token"] = token
    yield made
    with SessionLocal.begin() as session:
        session.execute(delete(CitizenReportRow).where(CitizenReportRow.device.in_(made["tokens"])))
        session.execute(delete(Operator).where(Operator.name.in_(made["operators"])))


def _submit(token, where=DADAR, **kw):
    with SessionLocal.begin() as session:
        row = intake.submit(
            session, intake.Submission(lat=where[0], lon=where[1], device_token=token, **kw)
        )
        return row.id, row.ward_id, row.score, json.loads(row.score_parts)


def test_reports_are_stored_in_their_ward_and_scored(db):
    rid, ward, score, parts = _submit(
        db["token"](),
        flooding=True,
        water_level_cm=40,
        text="Water at the bus stop",
        photo=jpeg_with_gps(),
    )
    assert ward == "G-N" and 0 <= score <= 1 and set(parts) == set(intake.WEIGHTS)
    assert score == pytest.approx(sum(p["value"] * p["weight"] for p in parts.values()), abs=0.002)
    with SessionLocal() as session:
        row = session.get(CitizenReportRow, rid)
        assert row.status == "pending" and row.photo and (photos.FOLDER / row.photo).exists()
        assert row.lat == round(DADAR[0], 4)


def test_reports_nearby_from_other_devices_raise_the_score(db):
    first = _submit(db["token"](), flooding=True)
    assert first[3]["nearby"]["value"] == 0.5
    _submit(db["token"](), where=(DADAR[0] + 0.001, DADAR[1]), flooding=True)
    _submit(db["token"](), where=(DADAR[0], DADAR[1] + 0.001), flooding=True)
    later = _submit(db["token"](), where=(DADAR[0] + 0.0005, DADAR[1]), flooding=True)
    assert later[3]["nearby"]["value"] == pytest.approx(0.8)  # (1 + 3) / (2 + 3)
    contradicted = _submit(db["token"](), where=(DADAR[0] - 0.0005, DADAR[1]), flooding=False)
    assert contradicted[3]["nearby"]["value"] < 0.5


def test_reports_outside_mumbai_in_the_future_or_inconsistent_are_refused(db):
    token = db["token"]()
    with pytest.raises(intake.Refused, match="24 wards"):
        _submit(token, where=SEA, flooding=True)
    with pytest.raises(intake.Refused, match="48 hours"):
        _submit(token, flooding=True, observed_at=datetime.now(UTC) + timedelta(hours=2))
    with pytest.raises(intake.Refused, match="48 hours"):
        _submit(token, flooding=True, observed_at=datetime.now(UTC) - timedelta(days=3))
    with pytest.raises(intake.Refused, match="no-flooding"):
        _submit(token, flooding=False, water_level_cm=30)


def test_a_device_is_limited_per_hour(db):
    token = db["token"]()
    for _ in range(intake.PER_HOUR):
        _submit(token, flooding=False)
    with pytest.raises(intake.TooMany):
        _submit(token, flooding=False)
    _submit(db["token"](), flooding=False)  # another device is not held back


def test_api_takes_a_report_with_a_photo_and_lists_it_without_private_details(db):
    client = TestClient(main.app)
    token = db["token"]()
    form = {
        "lat": str(DADAR[0]),
        "lon": str(DADAR[1]),
        "flooding": "true",
        "water_level_cm": "45",
        "note": "My phone number is 98xxxxxx",
        "lang": "mr",
    }
    files = {"photo": ("street.jpg", jpeg_with_gps(), "image/jpeg")}
    resp = client.post("/v1/reports", data=form, files=files, headers={"X-Device-Token": token})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ward_id"] == "G-N" and body["has_photo"] and body["status"] == "pending"
    assert set(body["score_parts"]) == set(intake.WEIGHTS)
    listed = client.get("/v1/reports", params={"hours": 1}).json()["features"]
    mine = [f for f in listed if f["properties"]["report_id"] == body["report_id"]]
    assert mine and "note" not in mine[0]["properties"] and "text" not in mine[0]["properties"]
    assert "device" not in mine[0]["properties"] and mine[0]["geometry"]["coordinates"] == [
        72.843,
        19.018,
    ]
    assert client.post("/v1/reports", data=form).status_code == 422  # no device token
    bad = {"photo": ("x.jpg", b"not an image", "image/jpeg")}
    assert (
        client.post(
            "/v1/reports", data=form, files=bad, headers={"X-Device-Token": token}
        ).status_code
        == 422
    )


def test_only_an_operator_validates_and_only_validated_reports_become_labels(db, tmp_path):
    rid = _submit(db["token"](), flooding=True, water_level_cm=30)[0]
    name = f"test-reviewer-{pysecrets.token_hex(3)}"
    db["operators"].append(name)
    with SessionLocal.begin() as session:
        secret = operators.add(session, name, "a long password 123")
    now = datetime.now(UTC)
    code = operators.code_at(secret, operators.step_of(now))
    with SessionLocal.begin() as session:
        with pytest.raises(operators.LoginError):
            review.decide(session, rid, name, "wrong password!!", code, True, now=now)
    with SessionLocal.begin() as session:
        with pytest.raises(ValueError, match="reason"):
            review.decide(session, rid, name, "a long password 123", code, False, now=now)
    with SessionLocal.begin() as session:
        row = review.decide(session, rid, name, "a long password 123", code, True, now=now)
        assert row.status == "validated" and row.reviewed_by == name
    out = tmp_path / "labels.csv"
    with SessionLocal() as session:
        assert review.labels(session, out) >= 1
    assert f"hazardlens:report:{rid}" in out.read_text("utf-8")

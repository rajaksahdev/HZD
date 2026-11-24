"""Stage 20: the feedback loop compares, checks drift, retrains, and promotes only if better."""

import json
import secrets as pysecrets
from datetime import UTC, date, datetime

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import delete, text
from sqlalchemy.exc import OperationalError

from alerts import operators
from api.db import CitizenReportRow, Operator, SessionLocal, engine
from feedback import cycle

CURRENT = {
    "held_out": {
        "n": 20,
        "hits": 16,
        "misses": 0,
        "false_alarms": 0,
        "pod": 1.0,
        "far": 0.0,
        "csi": 1.0,
        "brier": 0.010,
    },
    "season": {
        "year": 2025,
        "ward_days": 2928,
        "reported": 10,
        "model_ward_days": 1662,
        "model_caught": 10,
    },
}


def _with(**changes):
    out = json.loads(json.dumps(CURRENT))
    for key, value in changes.items():
        part, name = key.split("__")
        out[part][name] = value
    return out


def test_psi_is_small_for_the_same_distribution_and_large_for_a_shift():
    rng = np.random.default_rng(0)
    a = rng.gamma(1.0, 20.0, 5000)
    assert cycle.psi(a, rng.gamma(1.0, 20.0, 5000)) < 0.02
    assert cycle.psi(a, rng.gamma(1.0, 40.0, 5000)) > cycle.PSI_DRIFT
    assert cycle.psi(np.zeros(100), np.zeros(100)) == 0.0  # no spread: nothing to compare


def test_new_labels_replace_old_ones_for_the_same_ward_day():
    base = pd.DataFrame(
        {
            "date": [date(2025, 7, 1), date(2025, 7, 2)],
            "ward_id": ["A", "A"],
            "flooded": [1, 1],
            "year": [2025, 2025],
        }
    )
    new = pd.DataFrame(
        {
            "date": [date(2025, 7, 1), date(2026, 7, 9)],
            "ward_id": ["A", "L"],
            "flooded": [0, 1],
            "year": [2025, 2026],
        }
    )
    merged = cycle.merge(base, new).sort_values(["date", "ward_id"]).reset_index(drop=True)
    assert merged["flooded"].tolist() == [0, 1, 1] and len(merged) == 3
    assert cycle.merge(base, new.iloc[0:0]) is base


def test_the_rule_promotes_only_a_better_candidate():
    assert cycle.decide(0, CURRENT, CURRENT)[0] == "no change"
    better = _with(held_out__brier=0.005, season__model_ward_days=900)
    verdict, reasons = cycle.decide(12, CURRENT, better)
    assert verdict == "promote" and "900" in reasons[0]
    cases = {
        "catches fewer": _with(held_out__hits=15, held_out__brier=0.004),
        "not lower": _with(held_out__brier=0.009),
        "warns on": _with(held_out__brier=0.004, season__model_ward_days=1800),
    }
    for words, candidate in cases.items():
        verdict, reasons = cycle.decide(12, CURRENT, candidate)
        assert verdict == "keep current" and any(words in r for r in reasons), (words, reasons)


@pytest.fixture
def db():
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except OperationalError:
        pytest.skip("database not running")
    made = {"reports": [], "operators": []}
    yield made
    with SessionLocal.begin() as session:
        session.execute(delete(CitizenReportRow).where(CitizenReportRow.id.in_(made["reports"])))
        session.execute(delete(Operator).where(Operator.name.in_(made["operators"])))


def _report(
    session, made, flooding, status, is_test, ward="G-N", day=datetime(2025, 7, 8, 9, tzinfo=UTC)
):
    rid = pysecrets.token_hex(8)
    session.add(
        CitizenReportRow(
            id=rid,
            created_at=day,
            observed_at=day,
            lat=19.0178,
            lon=72.8426,
            ward_id=ward,
            flooding=flooding,
            language="en",
            device="test-device-" + rid,
            score=0.5,
            score_parts="{}",
            status=status,
            is_test=is_test,
        )
    )
    made["reports"].append(rid)


def test_only_validated_reports_become_labels_and_test_ones_only_when_asked(db):
    with SessionLocal.begin() as session:
        before = len(cycle.validated_labels(session))
        before_test = len(cycle.validated_labels(session, include_test=True))  # demo, e2e
        _report(session, db, True, "validated", False)
        _report(session, db, False, "validated", False)  # same ward-day: flooded wins
        _report(session, db, True, "pending", False)
        _report(session, db, True, "rejected", False, ward="L")
        _report(session, db, True, "validated", True, ward="A")
        session.flush()
        labels = cycle.validated_labels(session)
        assert len(labels) == before + 1
        row = labels[(labels["ward_id"] == "G-N") & (labels["date"] == date(2025, 7, 8))]
        assert row["flooded"].tolist() == [1]
        assert len(cycle.validated_labels(session, include_test=True)) == before_test + 2


def test_promotion_needs_the_rule_and_an_operator(db, tmp_path, monkeypatch):
    monkeypatch.setattr(cycle, "CYCLES", tmp_path)
    live_model, live_meta = (
        tmp_path / "live" / "flood_xgb.json",
        tmp_path / "live" / "flood_xgb_meta.json",
    )
    live_model.parent.mkdir()
    monkeypatch.setattr(cycle.flood, "MODEL_PATH", live_model)
    monkeypatch.setattr(cycle.flood, "META_PATH", live_meta)
    logged = []
    monkeypatch.setattr(cycle.registry, "log", lambda name, **kw: logged.append((name, kw)) or 7)

    def make(cycle_id, verdict):
        folder = tmp_path / cycle_id
        folder.mkdir()
        (folder / "flood_xgb.json").write_text("{}", "utf-8")
        (folder / "flood_xgb_meta.json").write_text('{"features": []}', "utf-8")
        (folder / "report.md").write_text("report", "utf-8")
        body = {"verdict": verdict, "reasons": ["why"], "candidate": CURRENT, "promoted": None}
        (folder / "cycle.json").write_text(json.dumps(body), "utf-8")

    name = f"test-trainer-{pysecrets.token_hex(3)}"
    db["operators"].append(name)
    with SessionLocal.begin() as session:
        secret = operators.add(session, name, "a long password 123")
    now = datetime.now(UTC)
    code = operators.code_at(secret, operators.step_of(now))

    make("kept", "keep current")
    with pytest.raises(ValueError, match="keep current"):
        cycle.promote("kept", name, "a long password 123", code, now)
    make("better", "promote")
    with pytest.raises(operators.LoginError):
        cycle.promote("better", name, "the wrong password", code, now)
    assert not live_model.exists() and not logged  # nothing changed in use
    done = cycle.promote("better", name, "a long password 123", code, now)
    assert done["version"] == 7 and done["by"] == name and live_model.exists()
    assert logged[0][0] == "flood" and "held_out_brier" in logged[0][1]["metrics"]
    with pytest.raises(ValueError, match="already"):
        cycle.promote("better", name, "a long password 123", code, now)

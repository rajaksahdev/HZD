"""Evaluation harness (Stage 30): the frozen test set, the methods, the scores and the cards.

Offline tests use hand-made tables with known answers. Database tests check the frozen
fingerprint against the labels and that the harness agrees with the stored Stage 29 replays.
"""

import json
import re
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from evaluation import card, data, methods, run, scores, testset
from models import registry
from replay import baseline

ROOT = Path(__file__).parents[1]
CARDS = ROOT / "docs" / "model_cards"


# --- The frozen test set ---------------------------------------------------------------------


def test_split_is_by_time_and_seasons_cover_the_test_years():
    ts = testset.load()
    assert ts.dev[1] < ts.test[0], "dev must end before test starts"
    assert ts.test == (date(2015, 1, 1), date(2025, 12, 31))
    days = ts.season_days()
    assert (
        len(days) == 11 * 122 and min(days) == date(2015, 6, 1) and max(days) == date(2025, 9, 30)
    )
    assert all(ts.in_season(d) and ts.in_test(d) for d in days)
    assert ts.kind_to_hazard() == {
        "flood": "flood",
        "flash_flood": "flood",
        "glof": "flood",
        "landslide": "landslide",
    }
    assert ts.fingerprint and len(ts.fingerprint) == 64
    assert set(ts.holdout_folds) == {
        "mumbai",
        "uttarakhand_alaknanda",
        "himachal_kullu_mandi",
        "sikkim",
        "wayanad",
        "nepal_bagmati",
    }


def _events(rows):
    return pd.DataFrame(rows, columns=["region_id", "event_id", "day", "kind"])


def test_fingerprint_ignores_order_and_dev_years_and_sees_any_test_change():
    ts = testset.load()
    rows = [
        ("mumbai", "a", date(2017, 8, 29), "flood"),
        ("sikkim", "b", date(2016, 7, 1), "landslide"),
        ("wayanad", "c", date(2007, 6, 25), "landslide"),  # dev: not in the fingerprint
        ("x", "d", date(2021, 4, 23), "avalanche"),
    ]  # avalanche: no hazard, not scored
    one, days = testset.fingerprint(_events(rows), ts)
    assert testset.fingerprint(_events(rows[::-1]), ts)[0] == one
    assert testset.fingerprint(_events(rows[:1] + rows[2:]), ts)[0] != one
    assert testset.fingerprint(_events(rows[:2]), ts)[0] == one
    assert days == {"mumbai": {"flood": 1}, "sikkim": {"landslide": 1}}


def test_a_second_freeze_needs_a_reason(tmp_path, monkeypatch):
    copy = tmp_path / "testset.yaml"
    copy.write_text(testset.PATH.read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.setattr(testset, "PATH", copy)
    other = _events([("mumbai", "new", date(2020, 7, 1), "flood")])
    with pytest.raises(ValueError, match="frozen"):
        testset.freeze(other)
    out = testset.freeze(other, reason="test")
    assert testset.load().fingerprint == out["fingerprint"]
    assert testset.raw()["changes"][-1]["reason"] == "test"
    assert "dev:" in copy.read_text(encoding="utf-8"), "the hand-written head is kept"


# --- Methods agree with replay.baseline ------------------------------------------------------


def test_steps_give_exactly_the_baseline_levels():
    rng = np.random.default_rng(1)
    rain = rng.uniform(0, 400, 2000)
    hand = np.where(rng.random(2000) < 0.1, np.nan, rng.uniform(0, 40, 2000))
    slope = np.where(rng.random(2000) < 0.1, np.nan, rng.uniform(0, 50, 2000))
    band = baseline.band(rain, baseline.FLOOD_MM)
    mine = np.maximum(band - methods.flood_step(hand), 0)
    assert (mine == baseline.flood_level(rain, hand)).all()
    band = baseline.band(rain, baseline.SLIDE_MM)
    mine = np.maximum(band - methods.landslide_step(slope), 0)
    assert (mine == baseline.landslide_level(rain, slope)).all()


def test_imd_day_d_is_the_imd_day_ending_on_the_next_morning():
    days = pd.date_range("2020-07-01", "2020-07-10")
    imd = pd.DataFrame({"query_cell": "q", "day": days.date, "rain_mm": np.arange(1.0, 11.0)})
    scored = methods.day_index([date(2020, 7, 3), date(2020, 7, 8)])  # not contiguous
    r = methods.imd_rain(imd, scored)
    assert r["rain"]["q"].tolist() == [4.0, 9.0]  # IMD day D+1
    assert r["rain3"]["q"].tolist() == [2 + 3 + 4.0, 7 + 8 + 9.0]  # IMD D-1, D, D+1
    assert r["heavy"]["q"].tolist() == [4.0, 9.0]  # max of D and D+1
    last = methods.imd_rain(imd, methods.day_index([date(2020, 7, 10)]))
    assert np.isnan(last["rain"]["q"].iloc[0]), "no IMD day after: unknown, not zero"


def test_era5_needs_all_24_hours_and_sums_the_two_days_before():
    days = pd.date_range("2020-07-01", "2020-07-05").date
    era5 = pd.DataFrame(
        {
            "query_cell": "q",
            "day": days,
            "rain_mm": [1.0, 2.0, 3.0, 4.0, 5.0],
            "hours": [24, 24, 24, 23, 24],
        }
    )
    r = methods.era5_rain(
        era5, methods.day_index([date(2020, 7, 3), date(2020, 7, 4), date(2020, 7, 5)])
    )
    assert r["rain"]["q"].tolist()[0] == 3.0 and np.isnan(r["rain"]["q"].tolist()[1])
    assert r["rain3"]["q"].tolist()[0] == 6.0 and np.isnan(r["rain3"]["q"].tolist()[2])


def _grid(band, steps, units, people=None, score=None):
    days = methods.day_index([date(2020, 7, 1) + timedelta(days=i) for i in range(len(band))])
    cells = pd.DataFrame(
        {
            "cell_id": [f"c{i}" for i in range(len(steps))],
            "u": units,
            "population": people or [10.0] * len(steps),
        }
    )
    band = np.asarray(band, dtype=float)
    return methods._grid(
        "m",
        "flood",
        days,
        ["A", "B"],
        band,
        band if score is None else score,
        cells,
        "u",
        np.asarray(steps),
    )


def test_pack_day_counts_orange_cells_people_and_missing_days():
    # units A, B; cells: A step 0, A step 1, B step 0, B never, no unit
    g = _grid(
        [[2, 0], [3, 2], [np.nan, 0]],
        [0, 1, 0, methods.NO_LEVEL, 0],
        ["A", "A", "B", "B", "Z"],
        people=[1.0, 2.0, 4.0, 8.0, 16.0],
    )
    pd_ = g.pack_day()
    assert pd_["orange_cells"].tolist()[:2] == [1, 3]
    assert pd_["orange_people"].tolist()[:2] == [1.0, 7.0]
    assert pd_["orange_share"].tolist()[1] == 3 / 5
    assert np.isnan(pd_["orange_cells"].iloc[2]), "a warnable unit without input: missing"
    lv = g.levels(date(2020, 7, 2), np.arange(5))
    assert lv.tolist() == [3, 2, 2, 0, 0]


def test_a_pack_the_method_can_never_warn_is_never_warned_not_missing():
    g = _grid([[2, 2]], [methods.NO_LEVEL, methods.NO_LEVEL], ["A", "B"])
    assert g.pack_day()["orange_cells"].tolist() == [0]


# --- Scores ----------------------------------------------------------------------------------


def test_event_days_hit_share_and_no_data():
    g = _grid([[2, 0], [1, 0], [np.nan, 0]], [0, 0, 0], ["A", "A", "B"], score=None)
    ev = pd.DataFrame(
        {
            "day": [date(2020, 7, 1), date(2020, 7, 2), date(2020, 7, 3)],
            "cell_id": ["c0", "c1", "c0"],
            "event_id": ["e1", "e2", "e3"],
            "kind": "flood",
            "title": ["one", "two", "three"],
        }
    )
    pos = {"c0": 0, "c1": 1, "c2": 2}
    rows = scores.event_days(g, ev, g.pack_day(), pos)
    assert rows["hit"].tolist() == [True, False, None]
    assert rows["orange_share"].iloc[0] == 2 / 3
    assert rows["score"].iloc[0] == 2.0
    p = scores.pod(rows)
    assert (p["scored"], p["hits"], p["no_data"], p["pod"]) == (2, 1, 1, 0.5)
    assert p["pod_90"][0] <= 0.5 <= p["pod_90"][1]


def test_interval_is_exact_when_every_day_agrees():
    lo, hi = scores.interval(np.array([[1, 1]] * 9), lambda s: s[0] / s[1])
    assert (lo, hi) == (1.0, 1.0)


def test_season_counts_warned_days_and_confirms_within_a_day():
    days = [date(2020, 7, d) for d in range(1, 11)]
    pack_day = pd.DataFrame(
        {
            "day": days,
            "orange_cells": [0, 5, 0, 0, 3, 0, 0, 0, 1, np.nan],
            "orange_share": [0, 0.5, 0, 0, 0.3, 0, 0, 0, 0.1, np.nan],
            "orange_people": 0,
            "score": 1.0,
        }
    )
    s = scores.season(pack_day, days, {date(2020, 7, 3), date(2020, 7, 9)})
    assert (s["season_days"], s["warned_days"], s["confirmed_days"]) == (9, 3, 2)
    assert s["warn_rate"] == 3 / 9


def test_pr_auc_of_a_perfect_ranking_is_one():
    days = [date(2020, 7, d) for d in range(1, 11)]
    pack_day = pd.DataFrame({"day": days, "score": np.arange(10.0)})
    r = scores.pr_auc(pack_day, days, {date(2020, 7, 10), date(2020, 7, 9)})
    assert r["pr_auc"] == 1.0 and r["base_rate"] == 0.2


def test_cell_contingency_counts_per_labelled_cell_day():
    g = _grid([[2, 0], [0, 0]], [0, 0, 0], ["A", "A", "B"])
    pos = pd.DataFrame({"day": [date(2020, 7, 1)] * 3, "cell_id": ["c0", "c1", "c2"]})
    neg = pd.DataFrame({"day": [date(2020, 7, 2)] * 2, "cell_id": ["c0", "c2"]})
    r = scores.cells(g, pos, neg, {"c0": 0, "c1": 1, "c2": 2})
    assert (r["hits"], r["misses"], r["false_alarms"], r["correct_no"]) == (2, 1, 0, 2)
    assert r["csi"] == 2 / 3


def test_lead_table_keeps_forecast_replays_in_the_test_years():
    stored = pd.DataFrame(
        {
            "region_id": "mumbai",
            "event_day": [date(2025, 8, 19)] * 2 + [date(2005, 7, 26)],
            "hazard": "flood",
            "lead_days": [0, 2, 0],
            "mode": ["forecast", "forecast", "forecast"],
            "max_level": [1, 2, 3],
            "cells_orange": 0,
            "event_cells": 5,
            "pack_orange": [0, 466, 9],
        }
    )
    t = scores.lead_table(stored, "mumbai", "flood", testset.load().in_test)
    assert t["level"].tolist() == ["yellow", "orange"]


# --- Safety and the cards --------------------------------------------------------------------


def test_the_harness_only_reads():
    for path in (ROOT / "evaluation").glob("*.py"):
        source = path.read_text(encoding="utf-8")
        assert not re.search(r"\b(INSERT|UPDATE|DELETE|DROP|CREATE|ALTER|TRUNCATE)\b", source), path
    assert "read_live" in (ROOT / "evaluation" / "data.py").read_text(encoding="utf-8")


def test_no_model_or_alert_code_imports_the_harness():
    """Scores describe models; they never become training data or alert input by the back door."""
    for folder in ("models", "alerts", "delivery", "console", "feedback", "pipelines", "replay"):
        for path in (ROOT / folder).rglob("*.py"):
            assert not re.search(
                r"^\s*(from|import) evaluation\b", path.read_text(encoding="utf-8"), re.M
            ), path


def test_the_rule_is_a_registered_model_with_its_command():
    files, what, command = registry.MODELS["baseline_rule"]
    assert files == ("baseline_rule.json",) and "Stage 30" in what
    assert command == card.COMMAND


def test_cards_carry_the_scoreboard_numbers():
    board = json.loads((CARDS / "scoreboard.json").read_text(encoding="utf-8"))
    assert board["testset"]["fingerprint"] == testset.load().fingerprint
    for hazard in ("flood", "landslide"):
        text_ = (CARDS / f"baseline_rule_{hazard}.md").read_text(encoding="utf-8")
        assert "Do not edit by hand" in text_
        for section in (
            "## Verdict",
            "## Split",
            "## Scores",
            "## Famous events",
            "## Known limits",
            "## Reproduce",
        ):
            assert section in text_
        for method, p in board["pooled"][hazard].items():
            if p["scored"]:
                assert f"| {card.TITLES[method]} | {p['scored']} | {p['hits']} |" in text_
        rule = board["pooled"][hazard]["rule_imd"]
        assert f"on {rule['hits']} of {rule['scored']} test disaster days" in text_
    index = (CARDS / "README.md").read_text(encoding="utf-8")
    assert all(f"`{name}`" in index for name in registry.MODELS)


# --- Database --------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def db():
    try:
        with data.live() as conn:
            conn.execute(text("SELECT 1 FROM events LIMIT 1"))
    except OperationalError:
        pytest.skip("database not running")


def test_the_frozen_fingerprint_matches_the_labels(db):
    with data.live() as conn:
        digest, days = testset.fingerprint(data.events(conn), testset.load())
    assert (
        digest == testset.load().fingerprint
    ), "labelled test events changed: freeze again on purpose with --freeze --reason"
    assert days == testset.load().test_event_days


def test_rule_on_era5_agrees_with_the_stored_observed_replays(db):
    """Same rain (ERA5 IST days), same rule: the harness must give the stored Stage 29 result."""
    stored = data.stored_replays()
    stored = stored[(stored["mode"] == "observed_as_forecast") & (stored["lead_days"] == 0)]
    stored = stored[stored["region_id"] == "himachal_kullu_mandi"]
    if stored.empty:
        pytest.skip("no observed replays stored for himachal_kullu_mandi")
    out = run.evaluate(["himachal_kullu_mandi"], log=lambda *_: None)
    ev = run.events_frame(out)
    ev = ev[ev["method"] == "rule_era5"]
    cells = out["packs"]["himachal_kullu_mandi"]["cells"]
    for r in stored.itertuples():
        mine = ev[(ev["day"] == r.event_day) & (ev["hazard"] == r.hazard)].iloc[0]
        assert int(mine["max_level"]) == r.max_level
        assert int(mine["cells_orange"]) == r.cells_orange
        assert round(mine["orange_share"] * cells) == r.pack_orange
    r = out["packs"]["himachal_kullu_mandi"]["result"]
    assert r["flood"]["rule_imd"]["season"]["season_days"] == 1342
    assert r["landslide"]["slope_only"]["season"]["warn_rate"] == 1.0

"""Stage 31: Mumbai flood model v2 (models/flood_v2.py) and its new labels."""

from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from evaluation import methods, testset
from models import flood_v2 as v2
from pipelines import labels

ROOT_LABELS = v2.SEARCH_CSV


def imd_table(values: dict[date, float], cell: str = "q1") -> pd.DataFrame:
    return pd.DataFrame([{"query_cell": cell, "day": d, "rain_mm": v} for d, v in values.items()])


def synthetic(n_years: int = 6, seed: int = 0) -> pd.DataFrame:
    """Days where floods follow rain and prior rain, and the tide pulls the wrong way."""
    rng = np.random.default_rng(seed)
    rows = []
    for y in range(2005, 2005 + n_years):
        for k in range(120):
            rain = rng.gamma(0.6, 30)
            prior = rng.gamma(0.8, 40)
            tide = rng.normal(4.5, 0.4)
            z = -9 + 1.8 * np.log1p(rain) + 0.6 * np.log1p(prior) - 1.0 * (tide - 4.5)
            rows.append({"day": date(y, 6, 1) + timedelta(days=k), "rain_mm": rain,
                         "prior2_mm": prior, "tide_high_m": tide,
                         "label": int(rng.random() < 1 / (1 + np.exp(-z)))})  # fmt: skip
    return pd.DataFrame(rows)


# --- Features follow the Stage 30 harness ----------------------------------------------------


def test_rain_features_read_the_imd_days_like_the_harness():
    d0 = date(2010, 7, 1)
    imd = imd_table({d0 + timedelta(days=k): float(10 * (k + 1)) for k in range(8)})
    days = [d0 + timedelta(days=3)]
    rf = v2.rain_features(imd, days)
    # rain on D is the IMD day D+1; the two IMD days before it are D-1 and D
    assert rf["rain_mm"].iloc[0, 0] == 50.0
    assert rf["prior2_mm"].iloc[0, 0] == 30.0 + 40.0
    harness = methods.imd_rain(imd, pd.DatetimeIndex([pd.Timestamp(d) for d in days]))
    assert rf["rain_mm"].iloc[0, 0] == harness["rain"].iloc[0, 0]
    assert rf["prior2_mm"].iloc[0, 0] == harness["rain3"].iloc[0, 0] - harness["rain"].iloc[0, 0]


def test_a_missing_imd_day_gives_no_feature():
    d0 = date(2010, 7, 1)
    imd = imd_table({d0: 5.0, d0 + timedelta(days=2): 5.0})  # D = d0+1: IMD D missing
    rf = v2.rain_features(imd, [d0 + timedelta(days=1)])
    assert np.isnan(rf["prior2_mm"].iloc[0, 0])


# --- The day part ----------------------------------------------------------------------------


def test_coefficients_are_never_negative():
    model = v2.fit(synthetic())
    assert all(c >= 0 for c in model["coef"].values())
    assert model["coef"]["tide_high_m"] == 0.0  # the data pull it below zero; the bound holds
    assert model["coef"]["rain_mm"] > 0


def test_more_rain_or_tide_never_lowers_the_chance():
    model = v2.fit(synthetic())
    rain = np.linspace(0, 400, 50)
    base = {"rain_mm": rain, "prior2_mm": np.full(50, 20.0), "tide_high_m": np.full(50, 4.5)}
    p = v2.probability(model, base)
    assert np.all(np.diff(p) >= 0)
    higher = v2.probability(model, {**base, "tide_high_m": np.full(50, 5.0)})
    assert np.all(higher >= p)


def test_out_of_year_never_fits_on_the_year_it_predicts(monkeypatch):
    table = synthetic(n_years=4)
    seen = []
    real_fit = v2.fit

    def spy(t, l2=v2.L2):
        seen.append(set(pd.to_datetime(t["day"]).dt.year))
        return real_fit(t, l2)

    monkeypatch.setattr(v2, "fit", spy)
    v2.out_of_year(table)
    assert len(seen) == 4
    assert all(len(s) == 3 for s in seen)
    assert set.union(*seen) == {2005, 2006, 2007, 2008}
    assert all(len(set.intersection(a, b)) < 3 for a, b in zip(seen, seen[1:], strict=False))


def test_levels_are_ordered_and_catch_their_share():
    prob = pd.Series(np.linspace(0.01, 0.99, 20))
    label = pd.Series([1] * 20)
    lv = v2.levels_from(prob, label)
    assert lv["yellow"] <= lv["orange"] <= lv["red"]
    for name, pod in v2.LEVEL_POD.items():
        assert (prob >= lv[name]).mean() >= pod


def test_band_keeps_missing_input_missing():
    cuts = {"yellow": 0.1, "orange": 0.3, "red": 0.6}
    b = v2.band([0.05, 0.1, 0.3, 0.6, np.nan], cuts)
    assert list(b[:4]) == [0, 1, 2, 3] and np.isnan(b[4])


# --- The cell part ---------------------------------------------------------------------------


def test_hand_steps():
    s = v2.steps([0.5, 1.0, 1.5, 3.0, np.nan], h0=1.0, h1=2.0)
    assert list(s) == [0, 0, 1, v2.NO_LEVEL, 0]


def test_cell_levels_warn_low_cells_and_never_high_ones():
    model = {"levels": {"yellow": 0.1, "orange": 0.3, "red": 0.6},
             "hand_steps": {"h0": 1.0, "h1": 3.0}}  # fmt: skip
    cells = pd.DataFrame({"query_cell": ["a", "a", "a", "b"], "hand_p10_m": [0.2, 2.0, 9.0, 0.2]})
    lv = v2.cell_levels({"a": 0.7, "b": 0.0}, cells, model)
    assert list(lv) == [3, 2, 0, 0]


# --- Labels ----------------------------------------------------------------------------------


def test_label_days_statuses():
    days = [date(2010, 7, k) for k in range(1, 8)]
    city = pd.DataFrame({"rain_mm": [5, 200, 10, 5, 150, 5, 150]},
                        index=pd.to_datetime(days))  # fmt: skip
    found = {date(2010, 7, 3)}
    searched = set()
    st = v2.label_days(days, city, found, searched).set_index("day")["status"]
    assert st[date(2010, 7, 3)] == "flood"
    assert st[date(2010, 7, 2)] == "next_to_flood"  # heavy, but next to the flood day
    assert st[date(2010, 7, 4)] == "next_to_flood"
    assert st[date(2010, 7, 5)] == "no_report"  # very heavy, inside the found episode (+-2 days)
    assert st[date(2010, 7, 7)] == "unsearched"  # very heavy, four days away, never searched
    st2 = v2.label_days(days, city, found, {date(2010, 7, 8)}).set_index("day")["status"]
    assert st2[date(2010, 7, 7)] == "no_report"  # a search next to it found nothing
    assert st[date(2010, 7, 1)] == "no_report"


def test_the_search_log_is_valid_and_before_the_test_set():
    log = pd.read_csv(ROOT_LABELS, dtype=str, keep_default_na=False)
    assert set(log.columns) >= {"day", "found", "places", "source_url", "notes"}
    assert set(log["found"]) <= {"yes", "none", "unclear"}
    ts = testset.load()
    for r in log.to_dict("records"):
        d = date.fromisoformat(r["day"])
        assert not ts.in_test(d), r["day"]
        if r["found"] == "yes":
            assert r["source_url"].startswith("http"), r["day"]
    assert (log["found"] == "yes").sum() >= 20


def test_stage31_flood_rows_are_all_dev_and_valid():
    table = labels.read()
    new = table[table["notes"].str.contains("Stage 31", regex=False)]
    assert len(new) > 0
    ts = testset.load()
    assert not any(ts.in_test(date.fromisoformat(d)) for d in new["date"])
    assert set(new["flooded"]) == {"1"}
    assert labels.problems(table, labels.load_wards()) == []


# --- The method in the harness ---------------------------------------------------------------


def test_the_harness_method_cuts_and_steps_like_the_model(monkeypatch):
    model = {"mean": {f: 0.0 for f in v2.FEATURES}, "std": {f: 1.0 for f in v2.FEATURES},
             "coef": {"rain_mm": 3.0, "prior2_mm": 0.0, "tide_high_m": 0.0}, "intercept": -12.0,
             "levels": {"yellow": 0.1, "orange": 0.3, "red": 0.6},
             "hand_steps": {"h0": 1.0, "h1": 1.0},
             "training": {"period": ["2005-01-01", "2014-12-31"], "flood_days": 26}}  # fmt: skip
    monkeypatch.setattr(v2, "load", lambda: model)
    monkeypatch.setattr(
        v2, "tide_highs", lambda days: pd.Series(4.5, index=pd.to_datetime(list(days)))
    )
    d0 = date(2020, 7, 1)
    imd = imd_table({d0 - timedelta(days=1): 0.0, d0: 0.0, d0 + timedelta(days=1): 300.0,
                     d0 + timedelta(days=2): 0.0})  # fmt: skip
    days = pd.DatetimeIndex([pd.Timestamp(d0 + timedelta(days=1)), pd.Timestamp(d0)])
    days = methods.day_index(days)
    cells = pd.DataFrame({"cell_id": ["low", "high"], "query_cell": ["q1", "q1"],
                          "hand_p10_m": [0.5, 4.0], "population": [10.0, 10.0]})  # fmt: skip
    grid = methods.flood_v2(cells, imd, days)
    on = grid.levels(d0, np.array([0, 1]))  # D = d0 reads the IMD day d0+1: 300 mm
    assert list(on) == [3, 0]
    off = grid.levels(d0 + timedelta(days=1), np.array([0, 1]))  # IMD d0+2: dry
    assert list(off) == [0, 0]


# --- The fitted model (built by python -m models.flood_v2 --train) ---------------------------


@pytest.fixture(scope="module")
def saved():
    if not v2.MODEL_PATH.exists():
        pytest.skip("flood_v2 not trained on this machine: python -m models.flood_v2 --train")
    return v2.load()


def test_training_stops_before_the_frozen_test_set():
    ts = testset.load()
    assert v2.DEV_END < ts.test[0]
    assert not ts.in_test(v2.DEV_END)
    assert all(not ts.in_test(d) for d in v2.dev_days())


def test_the_saved_model_was_fitted_on_dev_days_of_the_frozen_test_set(saved):
    ts = testset.load()
    tr = saved["training"]
    assert date.fromisoformat(tr["period"][1]) < ts.test[0]
    assert tr["flood_days"] >= 20
    assert all(c >= 0 for c in saved["coef"].values())


def test_a_dry_calm_day_gives_no_warning(saved):
    p = v2.probability(saved, {"rain_mm": [0.0], "prior2_mm": [0.0], "tide_high_m": [5.2]})
    assert v2.band(p, saved["levels"])[0] == 0


def test_26_july_2005_is_red_for_the_saved_model(saved):
    p = v2.probability(saved, {"rain_mm": [732.0], "prior2_mm": [40.0], "tide_high_m": [4.5]})
    assert v2.band(p, saved["levels"])[0] == 3

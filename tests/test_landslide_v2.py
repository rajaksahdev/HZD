"""Stage 32a: landslide model v2 (models/landslide_v2.py, models/monotone.py)."""

from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from evaluation import methods, testset
from models import landslide_v2 as lv2
from models import monotone


def daily(values: dict[date, float], cell: str = "q1") -> pd.DataFrame:
    return pd.DataFrame([{"query_cell": cell, "day": d, "rain_mm": v} for d, v in values.items()])


# --- Rain windows follow the harness ---------------------------------------------------------


def test_imd_windows_match_the_harness_three_day_rain():
    d0 = date(2010, 7, 1)
    table = daily({d0 + timedelta(days=k): float(k + 1) for k in range(30)})
    day = d0 + timedelta(days=20)
    s = lv2.sums(table, "imd", [day])
    harness = methods.imd_rain(table, pd.DatetimeIndex([pd.Timestamp(day)]))
    assert s["rain3"].iloc[0, 0] == harness["rain3"].iloc[0, 0] == 20 + 21 + 22
    assert s["rain15"].iloc[0, 0] == sum(range(8, 23))  # IMD days D-13..D+1


def test_era5_windows_end_on_the_day():
    d0 = date(2012, 7, 1)
    table = daily({d0 + timedelta(days=k): float(k + 1) for k in range(30)})
    day = d0 + timedelta(days=20)
    s = lv2.sums(table, "era5", [day])
    harness = methods.era5_rain(table.assign(hours=24), pd.DatetimeIndex([pd.Timestamp(day)]))
    assert s["rain3"].iloc[0, 0] == harness["rain3"].iloc[0, 0] == 19 + 20 + 21
    assert s["rain15"].iloc[0, 0] == sum(range(7, 22))


def test_a_missing_day_gives_no_window():
    d0 = date(2012, 7, 1)
    values = {d0 + timedelta(days=k): 5.0 for k in range(30)}
    del values[d0 + timedelta(days=10)]
    s = lv2.sums(daily(values), "era5", [d0 + timedelta(days=20)])
    assert np.isnan(s["rain15"].iloc[0, 0]) and np.isfinite(s["rain3"].iloc[0, 0])


def test_normals_use_only_years_before_the_test_set():
    rng = np.random.default_rng(1)
    days = pd.date_range("2000-01-01", "2020-12-31")
    table = pd.DataFrame({"query_cell": "q1", "day": days.date,
                          "rain_mm": rng.gamma(0.5, 10, len(days))})  # fmt: skip
    base = lv2.normals(table, "imd")
    table.loc[pd.to_datetime(table["day"]) > pd.Timestamp(lv2.DEV_END), "rain_mm"] = 10_000.0
    assert lv2.normals(table, "imd").equals(base)  # test-period rain changes nothing


# --- The model -------------------------------------------------------------------------------


def test_monotone_fit_keeps_coefficients_at_zero_or_above():
    rng = np.random.default_rng(0)
    x = rng.normal(size=(4000, 2))
    z = -3 + 1.5 * x[:, 0] - 1.0 * x[:, 1]
    y = (rng.random(4000) < 1 / (1 + np.exp(-z))).astype(int)
    m = monotone.fit(x, y)
    assert m["coef"][0] > 0 and m["coef"][1] == 0.0
    p = monotone.predict(m, np.column_stack([np.linspace(-2, 2, 50), np.zeros(50)]))
    assert np.all(np.diff(p) >= 0)


def test_more_rain_against_the_normal_never_lowers_the_chance():
    model = {"mean": [0.5, 0.5], "std": [1.0, 1.0], "coef": [0.4, 0.3], "intercept": -6.0}
    r = {"rain3_ratio": np.linspace(0, 5, 30), "rain15_ratio": np.full(30, 1.0)}
    assert np.all(np.diff(lv2.probability(model, r)) >= 0)


def rows_for(packs: dict[str, int], seed: int = 0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    out = []
    for region, n in packs.items():
        r3 = rng.gamma(1.0, 0.4, n)
        r15 = rng.gamma(2.0, 0.5, n)
        p = 1 / (1 + np.exp(-(-5 + 2 * np.log1p(r3) + np.log1p(r15))))
        out.append(pd.DataFrame({"region": region, "rain3_ratio": r3, "rain15_ratio": r15,
                                 "label": (rng.random(n) < p).astype(int)}))  # fmt: skip
    return pd.concat(out, ignore_index=True)


def test_out_of_pack_never_fits_on_the_pack_it_predicts(monkeypatch):
    rows = rows_for({"a": 3000, "b": 3000, "c": 3000})
    seen = []
    real = lv2.fit_rows

    def spy(r, l2=lv2.L2):
        seen.append(set(r["region"]))
        return real(r, l2)

    monkeypatch.setattr(lv2, "fit_rows", spy)
    lv2.out_of_pack(rows)
    assert sorted(map(sorted, seen)) == [["a", "b"], ["a", "c"], ["b", "c"]]


def test_levels_are_ordered():
    rows = rows_for({"a": 3000, "b": 3000, "c": 3000})
    m = lv2.fit_with_levels(rows)
    lv = m["levels"]
    assert lv["yellow"] <= lv["orange"] <= lv["red"]
    assert m["out_of_pack"]["orange"]["pod"] >= 0.8 - 1e-9


def test_label_rows_drop_the_days_next_to_a_landslide():
    days = pd.DatetimeIndex(pd.date_range("2010-07-01", periods=5))
    r = {k: pd.DataFrame({"q1": np.ones(5)}, index=days) for k in lv2.INPUTS}
    rows = lv2.label_rows(r, {("q1", date(2010, 7, 3))})
    got = dict(zip(rows["day"], rows["label"], strict=True))
    assert got == {date(2010, 7, 1): 0, date(2010, 7, 3): 1, date(2010, 7, 5): 0}


def test_local_rule_cuts_at_the_cells_own_percentiles():
    days = pd.DatetimeIndex(pd.date_range("2016-07-01", periods=4))
    s = {"rain3": pd.DataFrame({"q1": [10.0, 95.0, 100.0, 150.0]}, index=days)}
    norm = pd.DataFrame({"p95_3": [90.0], "p99_3": [100.0], "mean_15": [1.0]}, index=["q1"])
    assert list(lv2.local_band(s, norm)[:, 0]) == [0, 1, 2, 3]


# --- The harness method ----------------------------------------------------------------------


def test_the_harness_scores_each_pack_with_the_model_that_did_not_see_it(monkeypatch):
    fold = {
        "mean": [0.0, 0.0],
        "std": [1.0, 1.0],
        "coef": [5.0, 0.0],
        "intercept": -5.0,
        "levels": {"yellow": 0.2, "orange": 0.5, "red": 0.9},
        "packs": ["b", "c"],
    }
    other = {**fold, "coef": [0.0, 0.0], "intercept": -50.0, "packs": ["a", "c"]}
    model = {
        "folds": {"a": fold, "b": other},
        "sources": {"a": "era5", "b": "era5"},
        "normals": {"a": {"q1": {"p95_3": 50.0, "p99_3": 60.0, "mean_15": 100.0}}},
    }
    monkeypatch.setattr(lv2, "load", lambda: model)
    d0 = date(2016, 7, 1)
    table = daily({d0 + timedelta(days=k): (100.0 if k >= 20 else 1.0) for k in range(25)})
    days = methods.day_index([d0 + timedelta(days=22)])
    cells = pd.DataFrame(
        {
            "cell_id": ["steep", "mid", "flat"],
            "query_cell": ["q1"] * 3,
            "slope_mean_deg": [30.0, 20.0, 5.0],
            "population": [1.0] * 3,
        }
    )
    grid = methods.landslide_v2("a", cells, table, days)
    assert "b, c" in grid.notes[0]
    levels = grid.levels(d0 + timedelta(days=22), np.array([0, 1, 2]))
    assert levels[0] >= 2 and levels[1] == levels[0] - 1 and levels[2] == 0


# --- Split and saved model -------------------------------------------------------------------


def test_regions_are_the_frozen_holdout_folds_and_training_stops_before_test():
    ts = testset.load()
    assert list(lv2.REGIONS) == list(ts.holdout_folds)
    assert lv2.DEV_END < ts.test[0] and lv2.TRAIN_FROM < lv2.DEV_END


@pytest.fixture(scope="module")
def saved():
    if not lv2.MODEL_PATH.exists():
        pytest.skip("landslide_v2 not trained here: python -m models.landslide_v2 --train")
    return lv2.load()


def test_every_fold_leaves_its_pack_out(saved):
    for region, fold in saved["folds"].items():
        assert region not in fold["packs"]
        assert len(fold["packs"]) == len(lv2.REGIONS) - 1
    assert sorted(saved["final"]["packs"]) == sorted(lv2.REGIONS)


def test_the_saved_model_was_fitted_before_the_test_set(saved):
    ts = testset.load()
    for key in ("labels", "normals"):
        assert date.fromisoformat(saved["training"][key][1]) < ts.test[0]
    assert all(c >= 0 for f in [*saved["folds"].values(), saved["final"]] for c in f["coef"])
    assert saved["sources"]["nepal_bagmati"] == "era5"
    assert saved["sources"]["uttarakhand_alaknanda"] == "imd"

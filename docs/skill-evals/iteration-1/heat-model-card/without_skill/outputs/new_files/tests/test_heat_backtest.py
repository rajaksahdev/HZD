"""Stage 9 backtest and model card, on synthetic data (no data folder or database needed)."""

import json
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from models import heat
from models import heat_backtest as bt

LIMITS = {"yellow": 36.9, "orange": 37.8, "red": 39.4}


@pytest.fixture(scope="module")
def inputs():
    return bt.synthetic(seed=1, start=date(2024, 2, 1), end=date(2025, 3, 31))


@pytest.fixture(scope="module")
def results(inputs):
    return bt.backtest(*inputs)


def test_synthetic_inputs_have_the_shape_of_the_real_ones(inputs):
    climate, recent, rows = inputs
    assert list(climate.columns) == list(heat.CELLS) == list(recent.columns)
    assert min(climate.index).year == 1991 and max(climate.index).year == 2020
    assert {*heat.MODELS, "era5", "persistence", "climatology", "cell", "date"} <= set(rows)
    assert rows["date"].min() == date(2024, 2, 1)


def test_live_persistence_is_the_newest_era5_at_issue_time(inputs):
    _, recent, rows = inputs
    out = bt.add_live_persistence(rows.head(3), recent)
    first = out.iloc[0]
    assert bt.LIVE_LAG == timedelta(days=7)
    assert first["persistence_live"] == recent.at[first["date"] - timedelta(days=7), first["cell"]]


def test_months_and_the_embargo():
    assert bt.months(date(2024, 11, 15), date(2025, 1, 2)) == [
        (date(2024, 11, 1), date(2024, 11, 30)),
        (date(2024, 12, 1), date(2024, 12, 31)),
        (date(2025, 1, 1), date(2025, 1, 31)),
    ]
    assert bt.cutoff(date(2025, 2, 1)) == date(2025, 1, 25)  # issued 31 Jan, ERA5 6 days behind


def test_every_fold_learns_only_from_days_published_before_it(results):
    assert results["counts"]["folds"] >= 3
    for f in results["folds"]:
        month = date.fromisoformat(f["fold"] + "-01")
        published = month - timedelta(days=7)  # issued the day before, ERA5 6 days behind
        assert date.fromisoformat(f["learned_from"][1]) <= published
        assert date.fromisoformat(f["chosen_on"][1]) <= published
        assert f["method"] in heat.CANDIDATES


def test_changing_the_truth_of_a_month_does_not_change_its_forecast(inputs):
    """No leak: ERA5 in the test month and the embargo days is not used to forecast it."""
    climate, recent, rows = inputs
    rows = bt.add_live_persistence(rows, recent)
    month = (date(2025, 3, 1), date(2025, 3, 31))
    before, info, _ = bt.fold(rows, month, LIMITS)
    hidden = rows["date"] > month[0] - timedelta(days=7)  # not yet published at issue time
    changed = rows.copy()
    changed.loc[hidden, "era5"] += 5.0
    after, info2, _ = bt.fold(changed, month, LIMITS)
    assert info2["method"] == info["method"]
    np.testing.assert_allclose(after["deployed"], before["deployed"])
    np.testing.assert_allclose(after["probability"], before["probability"])


def test_month_without_enough_history_is_not_a_fold(inputs):
    _, recent, rows = inputs
    rows = bt.add_live_persistence(rows, recent)
    assert bt.fold(rows, (date(2024, 3, 1), date(2024, 3, 31)), LIMITS) is None


def test_totals_match_heat_scores(inputs, results):
    """The backtest's counts are the same as heat.scores on the same rows (per cell-day)."""
    climate, recent, rows = inputs
    limits = heat.thresholds(climate)
    complete = bt.add_live_persistence(rows, recent).dropna()
    pooled, _ = bt.run_folds(complete, limits)
    expected = heat.scores(pooled, limits, {"corrected_mean": "x"}).iloc[0]
    got = next(r for r in results["overall"] if r["key"] == "corrected_mean")
    assert got["orange_hits"] == expected["orange_hits"]
    assert got["orange_false"] == expected["orange_false"]
    assert got["mae"] == pytest.approx(expected["mae"])


def test_intervals_hold_the_point_estimate_and_repeat_with_the_seed(inputs, results):
    deployed = next(r for r in results["overall"] if r["key"] == "deployed")
    low, high = deployed["interval"]["mae"]
    assert low <= deployed["mae"] <= high
    again = bt.backtest(*inputs)
    assert next(r for r in again["overall"] if r["key"] == "deployed") == deployed


def test_resampling_whole_weeks():
    counts = bt.resample_counts(10, seed=3)
    assert counts.shape == (bt.BOOTSTRAP, 10)
    assert (counts.sum(axis=1) == 10).all()


def test_verdicts():
    assert bt.verdict(0.02, 0.2, "higher") == "better"
    assert bt.verdict(-0.3, -0.1, "higher") == "worse"
    assert bt.verdict(-0.3, -0.1, "lower") == "better"
    assert bt.verdict(-0.1, 0.1, "lower") == "no clear difference"
    assert bt.verdict(None, None, "higher") == "too few events to tell"


def test_spells_need_consecutive_days():
    d = date(2025, 4, 1)
    cells = pd.DataFrame(
        {
            "cell": ["c"] * 6,
            "date": [
                d,
                d + timedelta(1),
                d + timedelta(2),
                d + timedelta(4),
                d + timedelta(5),
                d + timedelta(6),
            ],
            "era5": [38.0, 38.0, 30.0, 38.0, 30.0, 30.0],
            "f": [30.0, 38.0, 30.0, 30.0, 30.0, 38.0],
        }
    )
    # ERA5 spells: days 1-2 (caught on day 2) and day 5 (missed); forecast spells: day 2, day 7
    assert bt.spells(cells, "f", 37.8) == {"observed": 2, "caught": 1, "forecast": 2, "false": 1}


def test_results_are_plain_json(results):
    text = json.dumps(results, allow_nan=False)
    assert json.loads(text)["thresholds"] == results["thresholds"]


def test_synthetic_card_is_marked_and_not_written_to_docs(results, tmp_path):
    text = bt.card(results, None, "cmd", synthetic=True)
    assert "SYNTHETIC TEST OUTPUT" in text.splitlines()[0]
    assert text.count("SYNTHETIC DATA") >= 2  # top and over the results
    assert "| as deployed" in text and "## Caveats and recommendations" in text
    with pytest.raises(SystemExit):
        bt.main(["--synthetic", "--card", str(bt.DOCS / "heat_card.md")])
    out = tmp_path / "card.md"
    assert bt.main(["--synthetic", "--end", "2024-12-31", "--card", str(out)]) == 0
    assert "SYNTHETIC" in out.read_text(encoding="utf-8")
    assert json.loads(out.with_suffix(".json").read_text(encoding="utf-8"))["data"] == "synthetic"


def test_card_without_results_has_no_scores():
    text = bt.card(None, None, "cmd")
    assert "Not yet backtested" in text and "SYNTHETIC" not in text
    assert "### All methods" not in text and "docs/heat.md" in text

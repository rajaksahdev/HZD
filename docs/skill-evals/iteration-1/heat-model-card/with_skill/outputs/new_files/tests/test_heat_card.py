"""Stage 9 model card: the heat backtest and card generator, on made-up data (no data/ needed,
no database)."""

import re
from datetime import date

import numpy as np
import pandas as pd
import pytest

from models import forecast, heat, heat_card

LIMITS = {"yellow": 36.9, "orange": 37.8, "red": 39.4}
SECTIONS = [
    "Verdict",
    "What it predicts",
    "Data",
    "Split",
    "Scores",
    "Reliability",
    "Famous events",
    "Known limits",
    "Reproduce",
]


@pytest.fixture(scope="module")
def synthetic():
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(forecast, "BOOTSTRAP", 60)  # fewer resamples keep the test quick
        yield heat_card.synthetic(command="pytest")


@pytest.fixture(scope="module")
def written(synthetic, tmp_path_factory):
    path = tmp_path_factory.mktemp("card") / "heat.md"
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(forecast, "BOOTSTRAP", 60)
        mp.setattr(heat_card, "synthetic", lambda command="": synthetic)
        result = heat_card.run(path, None, None, True, False, "pytest")
    return path, result


def test_card_has_every_section_in_order_and_says_synthetic(written):
    path, _ = written
    text = path.read_text(encoding="utf-8")
    assert text.startswith("# Heat - model card (SYNTHETIC DEMO - NOT REAL SCORES)")
    assert "made-up data" in text
    headings = re.findall(r"^## (.+)$", text, flags=re.M)
    assert headings == SECTIONS
    assert "(heat_reliability.svg)" in text
    assert (path.parent / "heat_reliability.svg").exists()


def test_reliability_svg_is_the_same_on_a_rerun(written, tmp_path):
    path, result = written
    again = tmp_path / "again.svg"
    heat_card.plot_reliability(result, again)
    assert again.read_bytes() == (path.parent / "heat_reliability.svg").read_bytes()


def test_baselines_and_counts_are_in_the_scores(written):
    _, result = written
    levels = result["levels"].set_index("key")
    assert {"model", *heat_card.BASELINES, "persistence"} == set(levels.index)
    cd = result["cell_days"]
    events = int((cd["era5"] >= result["inputs"].model["thresholds"]["orange"]).sum())
    assert levels.loc["model", "orange_hits"] + levels.loc["model", "orange_misses"] == events
    low, high = levels.loc["model", "orange_csi_range"]
    assert low <= levels.loc["model", "orange_csi"] <= high
    assert len(result["differences"]) == len(heat_card.BASELINES)


def test_test_rows_lie_in_the_test_period_only(written):
    _, result = written
    test = result["inputs"].test
    assert result["test_rows"]["date"].between(*test).all()


def test_synthetic_card_cannot_go_into_docs_model_cards():
    with pytest.raises(ValueError, match="synthetic"):
        heat_card.run(heat_card.CARD_DIR / "heat.md", None, None, True, False, "x")


def test_real_card_needs_a_test_period():
    with pytest.raises(ValueError, match="--test"):
        heat_card.run(heat_card.CARD_DIR / "heat.md", None, None, False, False, "x")


def test_split_refuses_a_test_period_that_overlaps_the_fit():
    model = {"fitted_on": ["2024-02-01", "2024-12-31"]}
    with pytest.raises(ValueError, match="training days"):
        heat_card.check_split(model, (date(2024, 12, 1), date(2025, 12, 31)))
    checks = heat_card.check_split(model, (date(2025, 1, 1), date(2025, 12, 31)))
    assert any("2015-01-01" in c for c in checks)  # recent climatology ends before the test


def test_ward_groups_cover_the_24_wards_once():
    wards = [w for members in heat_card.WARD_GROUPS.values() for w in members]
    assert len(wards) == len(set(wards)) == 24
    assert heat_card.group_of(pd.Series(["A", "T", "ZZ"])).tolist() == [
        "island city (A to G)",
        "eastern suburbs",
        "other",
    ]


def _cells(model, other, truth):
    days = [date(2025, 4, 1 + i // 2) for i in range(len(truth))]
    return pd.DataFrame(
        {
            "date": days,
            "cell": ["19.00N", "19.25N"] * (len(truth) // 2),
            "model": model,
            "other": other,
            "era5": truth,
        }
    )


def test_level_scores_count_cell_days():
    cd = _cells([38.0, 36.0, 38.0, 38.0], [0, 0, 0, 0], [38.5, 36.0, 37.0, 38.0])
    row = heat_card.level_scores(cd, {"model": "m"}, LIMITS).iloc[0]
    assert (row["orange_hits"], row["orange_misses"], row["orange_false"]) == (2, 0, 1)
    assert row["orange_csi"] == pytest.approx(2 / 3)
    assert row["mae"] == pytest.approx((0.5 + 0 + 1 + 0) / 4)


def test_paired_difference_reads_better_worse_and_same():
    truth = [38.5, 36.0] * 20
    perfect, never = truth, [30.0] * 40
    better = heat_card.csi_difference(_cells(perfect, never, truth), "model", "other", 37.8)
    assert better["diff"] == pytest.approx(1.0) and better["verdict"] == "model better"
    worse = heat_card.csi_difference(_cells(never, perfect, truth), "model", "other", 37.8)
    assert worse["verdict"] == "model worse"
    same = heat_card.csi_difference(_cells(perfect, perfect, truth), "model", "other", 37.8)
    assert same["diff"] == 0 and same["verdict"] == "not distinguishable"


def test_forward_years_fit_only_on_earlier_days(synthetic, monkeypatch):
    seen = []
    real_fit = heat.fit_maps

    def spy(rows):
        seen.append(rows["date"].max())
        return real_fit(rows)

    monkeypatch.setattr(heat, "fit_maps", spy)
    monkeypatch.setattr(forecast, "BOOTSTRAP", 20)
    columns = ["era5", "model", "prob", *heat_card.BASELINES, *heat_card.UPPER]
    table = heat_card.forward_years(synthetic, columns)
    assert list(table["year"]) == synthetic.forward
    assert [d < date(y, 1, 1) for d, y in zip(seen, synthetic.forward, strict=True)] == [True] * 2


def test_region_holdout_never_fits_on_the_held_out_group(synthetic, monkeypatch):
    seen = []
    real_fit = heat.fit_maps

    def spy(rows):
        seen.append(set(rows["ward_id"]))
        return real_fit(rows)

    monkeypatch.setattr(heat, "fit_maps", spy)
    monkeypatch.setattr(forecast, "BOOTSTRAP", 20)
    columns = ["era5", "model", "prob", *heat_card.BASELINES, *heat_card.UPPER]
    test_rows = heat_card.with_predictions(
        heat_card.in_period(synthetic.rows, synthetic.test), synthetic.model
    )
    table = heat_card.region_holdout(synthetic, test_rows, columns)
    assert list(table["group"]) == list(heat_card.WARD_GROUPS)
    for wards_fitted, members in zip(seen, heat_card.WARD_GROUPS.values(), strict=True):
        assert wards_fitted.isdisjoint(members)


def test_predict_is_what_a_run_serves():
    identity = {"forecast": [0.0, 100.0], "era5": [0.0, 100.0]}
    model = {
        "thresholds": LIMITS,
        "method": "corrected_median",
        "maps": {m: identity for m in [*heat.MODELS, "mean"]},
    }
    values = pd.DataFrame([[36.0, 38.0, 40.0]], columns=heat.MODELS)
    value, prob = heat.predict(values, model)
    assert value.iloc[0] == pytest.approx(38.0)
    assert prob.iloc[0] == pytest.approx(2 / 3)
    assert np.isfinite(value).all()

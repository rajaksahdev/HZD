"""Stage 33: ensemble uncertainty. Pure functions on small synthetic data, and the two new
sources (ensemble members, IMD real-time) parsed offline."""

import ast
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from evaluation import ensemble as ev
from models import ensemble as ens
from pipelines import ingest
from pipelines.sources import ensemble as src
from pipelines.sources import single_runs

ROOT = Path(__file__).resolve().parents[1]


# --- IMD days ----------------------------------------------------------------------------------


def test_imd_day_ends_at_03_utc():
    t = pd.Series(pd.to_datetime(["2026-07-01T03:00Z", "2026-07-01T04:00Z", "2026-06-30T04:00Z"]))
    assert list(ens.imd_day(t)) == [date(2026, 7, 1), date(2026, 7, 2), date(2026, 7, 1)]
    assert src.imd_day(datetime(2026, 7, 1, 3, tzinfo=UTC)) == date(2026, 7, 1)
    assert src.imd_day(datetime(2026, 7, 1, 4, tzinfo=UTC)) == date(2026, 7, 2)


def hourly_run(run: datetime, hours: int = 120, mm: float = 1.0) -> pd.DataFrame:
    rows = [{"run_time": run, "query_cell": "q1", "valid_time": run + timedelta(hours=h),
             "precip_mm": None if h == 0 else mm} for h in range(hours + 1)]  # fmt: skip
    return pd.DataFrame(rows)


def test_forecast_days_keeps_whole_days_after_the_run():
    run = datetime(2026, 7, 1, tzinfo=UTC)
    out = ens.forecast_days(hourly_run(run))
    assert list(out["lead"]) == [1, 2, 3]  # day R starts before the run: not as issued
    assert list(out["day"]) == [date(2026, 7, 2), date(2026, 7, 3), date(2026, 7, 4)]
    assert np.allclose(out["f"], 24.0)


def test_forecast_days_drops_a_day_with_a_missing_hour():
    run = datetime(2026, 7, 1, tzinfo=UTC)
    h = hourly_run(run)
    h.loc[h["valid_time"] == run + timedelta(hours=30), "precip_mm"] = None
    assert list(ens.forecast_days(h)["lead"]) == [1, 3]


# --- Error model ---------------------------------------------------------------------------------


def test_merged_edges_joins_small_bins_downwards():
    f = np.r_[np.zeros(50), np.full(40, 3.0), np.full(5, 100.0)]
    e = ens.merged_edges(f, min_pairs=30)
    counts = np.histogram(f, bins=e)[0]
    assert (counts >= 30).all() and e[0] == 0.0 and e[-1] == np.inf
    assert ens.merged_edges(np.ones(3), min_pairs=30) == [0.0, np.inf]


def test_fit_and_quantile_recover_a_known_error():
    rng = np.random.default_rng(0)
    f = rng.uniform(0, 80, 2000)
    o = np.expm1(np.log1p(f) + rng.normal(0, 0.5, f.size))
    p = pd.DataFrame({"lead": 1, "f": f, "o": o})
    err = ens.fit_errors(p)["1"]
    assert sum(len(r) for r in err["residuals"]) == 2000
    med = ens.quantile(err, np.array([10.0, 50.0]), np.array([0.5, 0.5]))
    assert np.allclose(med, 0.0, atol=0.08)
    q90 = ens.quantile(err, np.array([10.0]), np.array([0.9]))
    assert abs(q90[0] - 0.5 * 1.2816) < 0.1


def test_ranks_are_inside_zero_one_and_follow_the_errors():
    p = pd.DataFrame({"lead": 1, "f": np.zeros(100), "o": np.arange(100.0)})
    err = ens.fit_errors(p)
    u = ens.ranks(p, err)
    assert u.between(0, 1, inclusive="neither").all()
    assert (np.diff(u.to_numpy()) > 0).all()


def test_scenarios_with_no_error_equal_the_forecast_and_stay_dry_or_positive():
    err = {str(lead): {"edges": [0.0, np.inf], "residuals": [[0.0, 0.0]]} for lead in ens.LEADS}
    f = np.array([[5.0, 0.0, np.nan], [40.0, 2.0, 1.0]])
    u = np.random.default_rng(1).random((7, 2, 3))
    s = ens.scenarios(err, f, u)
    assert s.shape == (7, 2, 3)
    assert np.allclose(s[:, ~np.isnan(f)], np.broadcast_to(f[~np.isnan(f)], (7, 5)))
    assert np.isnan(s[:, 0, 2]).all()
    wide = {str(lead): {"edges": [0.0, np.inf], "residuals": [[-3.0, 3.0]]} for lead in ens.LEADS}
    assert (ens.scenarios(wide, f, u)[~np.isnan(ens.scenarios(wide, f, u))] >= 0).all()


def test_rank_draws_borrow_one_real_day_and_map_to_the_nearest_cell():
    tmpl = {"2026-07-01": {"a": {"1": 0.1, "2": 0.2, "3": 0.3}},
            "2026-07-02": {"a": {"1": 0.9, "2": 0.8, "3": 0.7}}}  # fmt: skip
    u = ens.rank_draws(tmpl, ["a"], 2, seed=5)
    got = sorted(tuple(np.round(r[0], 2)) for r in u)
    assert got == [(0.1, 0.2, 0.3), (0.9, 0.8, 0.7)]
    assert np.array_equal(u, ens.rank_draws(tmpl, ["a"], 2, seed=5))  # same seed, same draws


def test_nearest_falls_back_to_a_known_cell():
    import h3

    a = h3.latlng_to_cell(19.0, 72.8, 5)
    b = h3.grid_disk(a, 1)[1]
    far = h3.latlng_to_cell(27.0, 88.0, 5)
    assert ens.nearest([a, b, far], [a]) == {a: a, b: a, far: a}


def test_chance_is_the_share_at_or_above():
    x = np.array([[0.0, np.nan], [70.0, np.nan], [65.0, np.nan], [10.0, np.nan]])
    c = ens.chance(x, 64.5)
    assert c[0] == 0.5 and np.isnan(c[1])


# --- Paths and model inputs ---------------------------------------------------------------------


def test_paths_put_observed_before_the_run_and_scenarios_after():
    back = np.tile(np.arange(ens.BACK_DAYS + 1, dtype=float), (2, 1))  # day R = 14
    fut = np.full((3, 2, 3), 100.0) + np.arange(3)[None, None, :]  # R+1..R+3 = 100, 101, 102
    path = ens.paths(back, fut)
    assert path.shape == (3, 2, ens.BACK_DAYS + 4)
    assert (ens.at(path, 1) == 100).all() and (ens.at(path, 0) == 14).all()
    x = ens.flood_inputs(path, 1)  # rain = R+1, prior2 = R-1 + R
    assert (x["rain_mm"] == 100).all() and (x["prior2_mm"] == 13 + 14).all()
    x = ens.flood_inputs(path, 3)  # rain = R+3, prior2 = R+1 + R+2
    assert (x["rain_mm"] == 102).all() and (x["prior2_mm"] == 201).all()
    assert (ens.window(path, 1, 3) == 13 + 14 + 100).all()
    assert (ens.window(path, 1, 15) == sum(range(ens.BACK_DAYS + 1)) - 0 + 100).all()


def test_landslide_inputs_divide_by_the_normal():
    path = ens.paths(np.full((1, ens.BACK_DAYS + 1), 10.0), np.full((1, 1, 3), 10.0))
    r = ens.landslide_inputs(path, 1, np.array([60.0]), np.array([0.0]))
    assert np.allclose(r["rain3_ratio"], 0.5) and np.isnan(r["rain15_ratio"]).all()


def test_levels_apply_steps_and_never_warn_flat_or_high_cells():
    band = np.array([[2.0, np.nan], [3.0, 1.0]])  # (members, query cells)
    steps = np.array([0, 1, ens.NO_LEVEL, 0])
    cell_q = np.array([0, 0, 0, 1])
    lv = ens.levels(band, steps, cell_q)
    assert lv[0, :3].tolist() == [2, 1, 0] and np.isnan(lv[0, 3])
    assert lv[1].tolist() == [3, 2, 0, 1]
    assert ens.landslide_step([30.0, 20.0, 10.0, np.nan]).tolist() == [0, 1, ens.NO_LEVEL, 1]


def test_slope_steps_match_the_stage_29_rule():
    from evaluation import methods
    from replay import baseline

    assert (ens.FLAT_DEG, ens.STEEP_DEG) == (baseline.FLAT_DEG, baseline.STEEP_DEG)
    slopes = [0.0, 14.9, 15.0, 24.9, 25.0, 40.0, np.nan]
    assert ens.landslide_step(slopes).tolist() == methods.landslide_step(slopes).tolist()


def test_year_draws_take_whole_years():
    years = np.array([2005, 2005, 2006, 2007, 2007, 2007])
    for idx in ens.year_draws(years, 20, seed=1):
        picked = years[idx]
        for y in np.unique(picked):
            assert (picked == y).sum() % (years == y).sum() == 0


# --- Rules of the stage -------------------------------------------------------------------------


def test_scenarios_are_fitted_after_the_frozen_test_set():
    import yaml

    ts = yaml.safe_load((ROOT / "evaluation" / "testset.yaml").read_text(encoding="utf-8"))
    assert ens.FIT_SEASON[0] > pd.Timestamp(ts["test"][1]).date()
    assert ens.TEST_END == pd.Timestamp(ts["test"][1]).date()
    assert (
        ev.SEASONS[-1][1] <= ens.TEST_END and ev.SEASONS[0][0] >= single_runs.FIRST_RUN["ecmwf_ifs"]
    )


def test_models_ensemble_imports_nothing_from_evaluation_or_alerts():
    tree = ast.parse((ROOT / "models" / "ensemble.py").read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            names.add(node.module or "")
    banned = ("evaluation", "alerts", "delivery", "console")
    assert not [n for n in names if n.split(".")[0] in banned]


def test_live_output_is_marked_test():
    src_text = (ROOT / "models" / "ensemble.py").read_text(encoding="utf-8")
    assert '"test": True' in src_text


# --- Scores -------------------------------------------------------------------------------------


def test_crps_matches_the_definition():
    rng = np.random.default_rng(2)
    x, y = rng.gamma(2, 10, 30), np.asarray(25.0)
    brute = np.mean(np.abs(x - y)) - 0.5 * np.mean(np.abs(x[:, None] - x[None, :]))
    assert np.isclose(float(ev.crps_members(x, y)), brute)
    assert np.isclose(float(ev.crps_members(np.array([10.0]), np.asarray(4.0))), 6.0)


def test_brier_reliability_and_skill():
    assert ev.brier([1, 0, 0.5], [1, 0, 1]) == pytest.approx(0.25 / 3)
    rel = ev.reliability([0.05, 0.05, 0.95], [0, 1, 1])
    assert rel[0]["n"] == 2 and rel[0]["observed"] == 0.5 and rel[-1]["n"] == 1
    t = pd.DataFrame({"day": [1, 1, 2, 2], "a": [0.0, 0.1, 0.0, 0.1], "b": [0.2, 0.2, 0.2, 0.2]})
    point, lo, hi = ev.skill_interval(t, "a", "b")
    assert point == pytest.approx(1 - 0.2 / 0.8) and lo <= point <= hi


# --- Sources ------------------------------------------------------------------------------------


def ensemble_payload(run: datetime, members: int = 2, hours: int = 72):
    times = [(run + timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M") for h in range(hours)]
    hourly = {"time": times, "precipitation": [1.0] * hours}
    for m in range(1, members + 1):
        hourly[f"precipitation_member{m:02d}"] = [float(m)] * hours
    hourly["precipitation_member02"][40] = 999.0  # impossible: dropped, its day not stored
    return [{"utc_offset_seconds": 0, "hourly": hourly}]


def test_ensemble_parse_sums_imd_days_per_member_after_the_run():
    run = datetime(2026, 12, 7, 18, tzinfo=UTC)
    rows, dropped = src.parse(ensemble_payload(run), ["q1"], "ecmwf_ifs025", run)
    assert dropped == 1
    got = {(r["member"], r["day"]): r["rain_mm"] for r in rows}
    # 18 UTC run: IMD day 12-08 began before it; 12-09 (12-08 03:00..12-09 03:00) is whole
    assert (0, date(2026, 12, 8)) not in got
    assert got[(0, date(2026, 12, 9))] == 24.0 and got[(1, date(2026, 12, 9))] == 24.0
    assert got[(2, date(2026, 12, 9))] == 48.0
    assert (2, date(2026, 12, 10)) not in got  # hour 40 (12-09 10:00 UTC) is in IMD day 12-10
    assert got[(0, date(2026, 12, 10))] == 24.0
    assert {m for m, _ in got} == {0, 1, 2}


def test_ensemble_member_names():
    assert src.member_of("precipitation") == 0
    assert src.member_of("precipitation_member07") == 7
    assert src.member_of("time") is None
    assert {m: n for m, (_, n) in src.MODELS.items()} == {"ecmwf_ifs025": 51, "ncep_gefs025": 31}


def test_ensemble_is_a_live_feed_kept_out_of_all():
    assert "ensemble" in ingest.SOURCES and "ensemble" in ingest.NOT_IN_ALL
    with pytest.raises(SystemExit):
        ingest.main(["--region", "mumbai", "--source", "era5", "--sample", "3",
                     "--start", "2024-06-01", "--end", "2024-06-01"])  # fmt: skip


def test_sample_cells_prefers_labelled_cells_then_spreads(monkeypatch):
    import h3

    centre = h3.latlng_to_cell(30.0, 79.0, 5)
    ring = sorted(h3.grid_disk(centre, 3))
    cells = {c: h3.cell_to_latlng(c) for c in ring}
    monkeypatch.setattr(single_runs.build, "query_cells", lambda name, res=5: dict(cells))
    got = single_runs.sample_cells("x", 4)
    assert len(got) == 4 and centre in got  # no labels: starts at the centre
    picked = [c for c in got if c != centre]
    assert all(h3.grid_distance(centre, c) == 3 for c in picked)  # then as far as possible
    assert single_runs.sample_cells("x", 4) == got
    assert len(single_runs.sample_cells("x", None)) == len(cells)


def test_imd_realtime_refuses_nepal_and_labels_its_source():
    from types import SimpleNamespace

    import xarray as xr

    from pipelines.sources import imd_cells

    with pytest.raises(ValueError):
        imd_cells.ingest_realtime(SimpleNamespace(country="NPL", name="nepal_bagmati"), None,
                                  date(2026, 7, 1), date(2026, 7, 1))  # fmt: skip
    rain = xr.DataArray(np.full((1, 2, 2), 12.0), dims=("time", "lat", "lon"),
                        coords={"time": [np.datetime64("2026-07-01")], "lat": [19.0, 19.25],
                                "lon": [72.75, 73.0]})  # fmt: skip
    rows, bad = imd_cells.sample(rain, {"q": (19.05, 72.8)}, date(2026, 7, 1), date(2026, 7, 1),
                                 source="imd_rt")  # fmt: skip
    assert bad == 0 and rows == [{"source": "imd_rt", "query_cell": "q", "day": date(2026, 7, 1),
                                  "rain_mm": 12.0}]  # fmt: skip

"""Heat model card (Stage 9): a backtest of the saved heat model and the card that reports it.

What is scored  The saved model (data/processed/models/heat.json) exactly as a run serves it
                (models.heat.predict): the chosen corrected index against the fixed levels, and
                the probability (share of the three corrected models at orange or above).
Truth           ERA5 daily apparent temperature max in the ward's cell. There are no heat outcome
                labels (admissions, deaths) in the repository.
Unit            The ERA5 cell-day: the wards in one cell share one truth, so their values are
                averaged first (as in models.heat.scores). Intervals are 90%, from resampling
                whole days (models.forecast.csi_interval, and the same day blocks for the rest).
Splits          Time: the test period must start after the model's fitting period, or nothing
                is scored. Forward: each year scored with the correction refitted on every
                archived day before it (the method stays the saved one). Region: the correction
                refitted without one ward group (island city, western suburbs, eastern suburbs)
                and scored on that group.
Baselines       The fixed levels on the uncorrected forecasts (multi-model mean and each model),
                persistence as available live (ERA5 six days back), climatology; ERA5 yesterday
                is shown as an upper reference that no live run has.
Synthetic       --synthetic makes up a dataset with the same columns and runs everything on it,
                to show the code working where data/ is missing. That card says so in its title
                and cannot be written into docs/model_cards/, and nothing is registered.

python -m models.heat --card docs/model_cards/heat.md --test 2025-01-01 2025-12-31 \
    --forward 2025 2026
python -m models.heat --card <scratch>/heat.md --synthetic             demo on made-up data
"""

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score

from api.config import ROOT
from models import blend, forecast, heat, registry

CARD_DIR = ROOT / "docs" / "model_cards"
LEVELS = ("yellow", "orange", "red")
ALERT = "orange"  # Stage 13 alerts from orange
FAR_TARGET = 0.5  # the project's false-alarm target
MIN_BIN = 20  # reliability bins with fewer cell-days are drawn hollow ("thin")
SEED = 0
RECENT_YEARS = 10  # the recent climatology: this many years of ERA5 before the test
WARD_GROUPS = {  # Mumbai City district, then Mumbai Suburban split west and east
    "island city (A to G)": ["A", "B", "C", "D", "E", "F-N", "F-S", "G-N", "G-S"],
    "western suburbs": ["H-E", "H-W", "K-E", "K-W", "P-N", "P-S", "R-C", "R-N", "R-S"],
    "eastern suburbs": ["L", "M-E", "M-W", "N", "S", "T"],
}
SEASONS = {  # IMD seasons
    "winter (Jan-Feb)": (1, 2),
    "pre-monsoon (Mar-May)": (3, 4, 5),
    "monsoon (Jun-Sep)": (6, 7, 8, 9),
    "post-monsoon (Oct-Dec)": (10, 11, 12),
}
FAMOUS = {date(2025, 10, 23): "October heat"}  # the heat day in the project's famous-events list
HOTTEST = 3  # also the hottest test days in ERA5
PRIMARY = "mean"  # the heat baseline: the fixed levels without correction
BASELINES = {
    "mean": "fixed levels, uncorrected multi-model mean",
    "ecmwf_ifs025": "fixed levels, uncorrected ECMWF",
    "gfs_seamless": "fixed levels, uncorrected GFS",
    "icon_seamless": "fixed levels, uncorrected ICON",
    "persistence_live": "persistence as available live (ERA5 6 days earlier)",
    "climatology": "climatology (1991-2020 mean for the day)",
}
UPPER = {"persistence": "ERA5 yesterday (not available live; reference only)"}


@dataclass
class Inputs:
    rows: pd.DataFrame  # models.heat.table rows for every archived day, plus persistence_live
    climate: pd.DataFrame  # ERA5 daily index per cell, CLIMATE years
    recent: pd.DataFrame  # ERA5 daily index per cell, recent years up to the last day
    model: dict  # the saved model: thresholds, maps, method, fitted_on
    test: tuple[date, date]
    forward: list[int]
    version: str
    command: str
    synthetic: bool = False
    data_notes: list[str] = field(default_factory=list)
    model_sha: str | None = None


# --- Splits ---------------------------------------------------------------------------------


def check_split(model: dict, test: tuple[date, date]) -> list[str]:
    """Refuse a test period that overlaps what the model was fitted on; list what was checked."""
    fitted = [date.fromisoformat(d) for d in model["fitted_on"]]
    if test[0] > test[1]:
        raise ValueError(f"test period runs backwards: {test[0]} to {test[1]}")
    if test[0] <= fitted[1]:
        raise ValueError(
            f"test starts {test[0]} but the model was fitted on days up to {fitted[1]}: "
            "that would score it on its own training days"
        )
    if heat.CLIMATE[1] >= test[0].year:
        raise ValueError(f"levels come from ERA5 {heat.CLIMATE}, which overlaps the test")
    first, last = recent_span(test)
    return [
        f"The test starts on {test[0]}, after the last fitting day ({fitted[1]}).",
        f"Levels come from ERA5 {heat.CLIMATE[0]}-{heat.CLIMATE[1]}, before the test.",
        f"The recent climatology uses ERA5 from {first} to {last}, before the test.",
        "ERA5 enters only as truth and in the baselines. Live persistence uses ERA5 six days "
        "back, what was published at issue time; ERA5 yesterday is a reference only.",
        "Forecast inputs come from Open-Meteo's historical forecast archive, which stitches "
        "each model's newest short-lead runs: hours late in the IST day can come from runs "
        "started that day. The scores are for a lead of under about a day, possibly a little "
        "better than a forecast issued the evening before (see Known limits).",
    ]


def recent_span(test: tuple[date, date]) -> tuple[date, date]:
    start = test[0]
    return date(start.year - RECENT_YEARS, start.month, start.day), start - timedelta(days=1)


def in_period(rows: pd.DataFrame, period: tuple[date, date]) -> pd.DataFrame:
    days = rows["date"]
    return rows[(days >= period[0]) & (days <= period[1])]


def group_of(wards: pd.Series) -> pd.Series:
    lookup = {w: g for g, members in WARD_GROUPS.items() for w in members}
    return wards.map(lambda w: lookup.get(w, "other"))


# --- Predictions and the cell-day table -----------------------------------------------------


def with_predictions(rows: pd.DataFrame, model: dict) -> pd.DataFrame:
    out = rows.reset_index(drop=True).copy()
    value, prob = heat.predict(out, model)
    out["model"] = value.to_numpy()
    out["prob"] = prob.to_numpy()
    return out


def monthly_frequency(daily: pd.DataFrame, limit: float) -> pd.DataFrame:
    """Share of days at or above `limit`, per calendar month and cell."""
    hot = (daily >= limit).astype(float).where(daily.notna())
    return hot.groupby([d.month for d in daily.index]).mean().reindex(range(1, 13))


def add_climatology_probability(rows: pd.DataFrame, freq: pd.DataFrame, name: str) -> None:
    rows[name] = [
        freq.at[d.month, c] if c in freq.columns else np.nan
        for d, c in zip(rows["date"], rows["cell"], strict=True)
    ]


def cell_days(rows: pd.DataFrame, columns: list[str]) -> pd.DataFrame:
    """One row per ERA5 cell-day: the wards' values averaged."""
    return rows.groupby(["date", "cell"])[columns].mean().reset_index()


def _grid(cd: pd.DataFrame, column: str) -> np.ndarray:
    """(days, cells) array, the shape models.forecast.csi_interval expects."""
    return cd.pivot(index="date", columns="cell", values=column).to_numpy(dtype=float)


def _per_day(fc: np.ndarray, obs: np.ndarray, limit: float) -> np.ndarray:
    return np.array([forecast.contingency(fc[i], obs[i], limit) for i in range(fc.shape[0])])


def _resampled(cd: pd.DataFrame, stat) -> tuple[float, float]:
    """90% interval of stat(positions) over whole-day resamples (same seed and count as
    models.forecast.csi_interval)."""
    groups = list(cd.groupby("date").indices.values())
    if not groups:
        return float("nan"), float("nan")
    rng = np.random.default_rng(SEED)
    picks = rng.integers(0, len(groups), size=(forecast.BOOTSTRAP, len(groups)))
    values = np.array([stat(np.concatenate([groups[i] for i in p])) for p in picks], float)
    if np.isnan(values).all():
        return float("nan"), float("nan")
    return float(np.nanquantile(values, 0.05)), float(np.nanquantile(values, 0.95))


def _csi(fc: np.ndarray, obs: np.ndarray, limit: float) -> float:
    return forecast.scores(*forecast.contingency(fc, obs, limit))["csi"]


# --- Scores ---------------------------------------------------------------------------------


def level_scores(cd: pd.DataFrame, keys: dict, limits: dict) -> pd.DataFrame:
    """POD, FAR, CSI, frequency bias per level with day-block intervals; MAE and bias in degC."""
    obs = _grid(cd, "era5")
    out = []
    for key, label in keys.items():
        fc = _grid(cd, key)
        ok = np.isfinite(fc) & np.isfinite(obs)
        error = fc[ok] - obs[ok]
        per_day_err = np.column_stack(
            [np.nansum(np.abs(fc - obs), axis=1), (np.isfinite(fc) & np.isfinite(obs)).sum(axis=1)]
        )
        row = {
            "key": key,
            "method": label,
            "cases": int(ok.sum()),
            "mae": float(np.abs(error).mean()) if error.size else np.nan,
            "mae_range": blend._day_bootstrap(per_day_err),
            "bias_c": float(error.mean()) if error.size else np.nan,
        }
        for lv in LEVELS:
            hits, misses, false = forecast.contingency(fc.ravel(), obs.ravel(), limits[lv])
            sc = forecast.scores(hits, misses, false)
            days = _per_day(fc, obs, limits[lv])
            row |= {
                f"{lv}_hits": hits,
                f"{lv}_misses": misses,
                f"{lv}_false": false,
                f"{lv}_pod": sc["pod"],
                f"{lv}_far": sc["far"],
                f"{lv}_csi": sc["csi"],
                f"{lv}_bias": sc["bias"],
                f"{lv}_csi_range": forecast.csi_interval(fc, obs, limits[lv]),
                f"{lv}_pod_range": blend._day_bootstrap(np.c_[days[:, 0], days[:, 0] + days[:, 1]]),
                f"{lv}_far_range": blend._day_bootstrap(np.c_[days[:, 2], days[:, 0] + days[:, 2]]),
            }
        out.append(row)
    return pd.DataFrame(out)


def csi_difference(cd: pd.DataFrame, a: str, b: str, limit: float) -> dict:
    """CSI of a minus CSI of b, with a paired 90% interval (the same days resampled for both)."""
    fa, fb, obs = (cd[c].to_numpy(dtype=float) for c in (a, b, "era5"))
    diff = _csi(fa, obs, limit) - _csi(fb, obs, limit)
    low, high = _resampled(cd, lambda i: _csi(fa[i], obs[i], limit) - _csi(fb[i], obs[i], limit))
    if not np.isfinite(low):
        verdict = "cannot tell (no events)"
    elif low > 0:
        verdict = "model better"
    elif high < 0:
        verdict = "model worse"
    else:
        verdict = "not distinguishable"
    return {"baseline": b, "diff": diff, "range": (low, high), "verdict": verdict}


def probability_scores(cd: pd.DataFrame, limit: float, references: dict) -> dict:
    """Brier (and skill against each climatology), PR-AUC of the probability and of the index."""
    event = (cd["era5"].to_numpy() >= limit).astype(float)
    prob = cd["prob"].to_numpy(dtype=float)
    se = (prob - event) ** 2
    out = {
        "cases": len(cd),
        "events": int(event.sum()),
        "base_rate": float(event.mean()) if len(cd) else np.nan,
        "brier": float(se.mean()) if len(cd) else np.nan,
        "brier_range": blend._day_bootstrap(
            cd.assign(se=se, n=1).groupby("date")[["se", "n"]].sum().to_numpy()
        ),
        "skill": {},
        "pr_auc": {},
    }
    for name, column in references.items():
        clim = cd[column].to_numpy(dtype=float)
        if not np.isfinite(clim).any():
            continue
        result = blend.brier(prob, event, clim)
        ok = np.isfinite(clim)
        ref_se = np.where(ok, (clim - event) ** 2, np.nan)
        sums = (
            cd.assign(a=np.where(ok, se, 0.0), b=np.nan_to_num(ref_se))
            .groupby("date")[["a", "b"]]
            .sum()
            .to_numpy()
        )
        low, high = blend._day_bootstrap(sums)
        out["skill"][name] = (result["skill"], (1 - high, 1 - low))
    for name, column in (
        ("probability", "prob"),
        ("corrected index", "model"),
        ("uncorrected mean (baseline)", "mean"),
    ):
        score = cd[column].to_numpy(dtype=float)
        out["pr_auc"][name] = (
            _pr_auc(event, score),
            _resampled(cd, lambda i, s=score: _pr_auc(event[i], s[i])),
        )
    return out


def _pr_auc(event: np.ndarray, score: np.ndarray) -> float:
    ok = np.isfinite(score)
    if event[ok].sum() == 0 or event[ok].sum() == ok.sum():
        return float("nan")
    return float(average_precision_score(event[ok], score[ok]))


def warn_rates(cd: pd.DataFrame, limit: float) -> pd.DataFrame:
    """Share of cell-days warned at orange or above, by season, beside how often it happened."""
    months = np.array([d.month for d in cd["date"]])
    rows = []
    for name, chosen in {**SEASONS, "whole test period": tuple(range(1, 13))}.items():
        sel = cd[np.isin(months, chosen)]
        rows.append(
            {
                "season": name,
                "cases": len(sel),
                "observed": float((sel["era5"] >= limit).mean()) if len(sel) else np.nan,
                "model": float((sel["model"] >= limit).mean()) if len(sel) else np.nan,
                "mean": float((sel["mean"] >= limit).mean()) if len(sel) else np.nan,
            }
        )
    return pd.DataFrame(rows)


def brief(cd: pd.DataFrame, key: str, limits: dict) -> dict:
    """The few numbers the forward and region tables need."""
    obs, fc = _grid(cd, "era5"), _grid(cd, key)
    hits, misses, false = forecast.contingency(fc.ravel(), obs.ravel(), limits[ALERT])
    ok = np.isfinite(fc) & np.isfinite(obs)
    return {
        "days": cd["date"].nunique(),
        "cases": int(ok.sum()),
        "events": hits + misses,
        "hits": hits,
        "misses": misses,
        "false": false,
        "csi": forecast.scores(hits, misses, false)["csi"],
        "csi_range": forecast.csi_interval(fc, obs, limits[ALERT]),
        "mae": float(np.abs(fc[ok] - obs[ok]).mean()) if ok.any() else np.nan,
    }


def forward_years(inp: Inputs, columns: list[str]) -> pd.DataFrame:
    """Each year scored with the correction refitted on every archived day before it."""
    limits, rows = inp.model["thresholds"], inp.rows
    out = []
    for year in inp.forward:
        start = date(year, 1, 1)
        train = rows[rows["date"] < start]
        test = rows[(rows["date"] >= start) & (rows["date"] <= date(year, 12, 31))]
        row = {"year": year, "train": None}
        if len(train) and len(test):
            refit = {**inp.model, "maps": heat.fit_maps(train)}
            scored = cell_days(with_predictions(test, refit), columns)
            row |= {"train": (train["date"].min(), train["date"].max())}
            row |= brief(scored, "model", limits)
            row["mean_csi"] = brief(scored, "mean", limits)["csi"]
            row["persistence_live_csi"] = brief(scored, "persistence_live", limits)["csi"]
            row["last_day"] = test["date"].max()
        out.append(row)
    return pd.DataFrame(out)


def region_holdout(inp: Inputs, test_rows: pd.DataFrame, columns: list[str]) -> pd.DataFrame:
    """Correction refitted without each ward group, scored on that group, beside the saved
    (pooled) correction on the same wards and days."""
    limits = inp.model["thresholds"]
    fitted = tuple(date.fromisoformat(d) for d in inp.model["fitted_on"])
    train = in_period(inp.rows, fitted)
    train_group, test_group = group_of(train["ward_id"]), group_of(test_rows["ward_id"])
    out = []
    for name in [*WARD_GROUPS, "other"]:
        inside = test_rows[(test_group == name).to_numpy()]
        if inside.empty:
            continue
        others = train[(train_group != name).to_numpy()]
        refit = {**inp.model, "maps": heat.fit_maps(others)}
        held = cell_days(with_predictions(inside, refit), columns)
        pooled = cell_days(inside, columns)
        h, p = brief(held, "model", limits), brief(pooled, "model", limits)
        out.append(
            {
                "group": name,
                "wards": inside["ward_id"].nunique(),
                "cells": ", ".join(sorted(inside["cell"].unique())),
                **{k: h[k] for k in ("cases", "events", "hits", "misses", "false")},
                "csi_held": h["csi"],
                "csi_held_range": h["csi_range"],
                "csi_pooled": p["csi"],
                "mae_held": h["mae"],
                "mae_pooled": p["mae"],
            }
        )
    return pd.DataFrame(out)


def famous_events(predicted: pd.DataFrame, test: tuple[date, date], limits: dict) -> pd.DataFrame:
    """Ward by ward on the famous heat days and the hottest test days: ERA5 hindcast as truth,
    the archived forecast as the warning."""
    in_test = in_period(predicted, test)
    city = in_test.groupby("date")["era5"].max().sort_values(ascending=False)
    days = dict(FAMOUS)
    for day in city.index:
        if len(days) >= len(FAMOUS) + HOTTEST:
            break
        days.setdefault(day, "hottest test day in ERA5")
    out = []
    for day, what in days.items():
        sel = predicted[predicted["date"] == day]
        row = {"date": day, "what": what, "test": test[0] <= day <= test[1], "found": len(sel) > 0}
        if len(sel):
            seen = sel["era5"] >= limits[ALERT]
            said = sel["model"] >= limits[ALERT]
            row |= {
                "era5_max": float(sel["era5"].max()),
                "forecast_range": (float(sel["model"].min()), float(sel["model"].max())),
                "wards": len(sel),
                "observed": int(seen.sum()),
                "warned": int(said.sum()),
                "hits": int((seen & said).sum()),
                "misses": int((seen & ~said).sum()),
                "false": int((~seen & said).sum()),
            }
        out.append(row)
    return pd.DataFrame(out)


# --- Backtest -------------------------------------------------------------------------------


def backtest(inp: Inputs) -> dict:
    checks = check_split(inp.model, inp.test)
    limits = inp.model["thresholds"]
    rows = inp.rows.copy()
    add_climatology_probability(rows, monthly_frequency(inp.climate, limits[ALERT]), "p_clim")
    first, last = recent_span(inp.test)
    recent = inp.recent[[first <= d <= last for d in inp.recent.index]]
    add_climatology_probability(rows, monthly_frequency(recent, limits[ALERT]), "p_recent")
    inp = Inputs(**{**inp.__dict__, "rows": rows})

    predicted = with_predictions(rows, inp.model)
    test_rows = in_period(predicted, inp.test)
    if test_rows.empty:
        raise RuntimeError(f"no archived forecast days in the test period {heat.span(inp.test)}")
    columns = ["era5", "model", "prob", *BASELINES, *UPPER, "p_clim", "p_recent"]
    cd = cell_days(test_rows, columns)
    keys = {"model": "this model: " + heat.CANDIDATES[inp.model["method"]]}
    levels = level_scores(cd, {**keys, **BASELINES, **UPPER}, limits)
    differences = [csi_difference(cd, "model", b, limits[ALERT]) for b in BASELINES]
    probability = probability_scores(
        cd,
        limits[ALERT],
        {
            f"monthly climatology {heat.CLIMATE[0]}-{heat.CLIMATE[1]}": "p_clim",
            f"monthly climatology {first.year}-{last.year}": "p_recent",
        },
    )
    rel = blend.reliability(
        cd["prob"].to_numpy(dtype=float), (cd["era5"] >= limits[ALERT]).to_numpy(dtype=float)
    )
    return {
        "inputs": inp,
        "checks": checks,
        "test_rows": test_rows,
        "cell_days": cd,
        "levels": levels,
        "differences": differences,
        "probability": probability,
        "reliability": rel,
        "warn": warn_rates(cd, limits[ALERT]),
        "forward": forward_years(inp, columns),
        "region": region_holdout(inp, test_rows, columns),
        "famous": famous_events(predicted, inp.test, limits),
    }


# --- Reliability plot -----------------------------------------------------------------------


def plot_reliability(result: dict, path: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    matplotlib.rcParams["svg.hashsalt"] = "hazardlens-heat-card"  # same file on every rerun
    rel, prob = result["reliability"], result["probability"]
    inp = result["inputs"]
    fig, ax = plt.subplots(figsize=(5.2, 4.6))
    ax.plot([0, 1], [0, 1], color="#999999", lw=1, ls="--", label="perfect")
    ax.axhline(
        prob["base_rate"], color="#7a7a7a", lw=1, ls=":", label="climatology (test base rate)"
    )
    if len(rel):
        ax.plot(rel["forecast"], rel["observed"], color="#c2410c", lw=1.2)
        thick = rel["cases"] >= MIN_BIN
        ax.scatter(
            rel.loc[thick, "forecast"],
            rel.loc[thick, "observed"],
            color="#c2410c",
            zorder=3,
            label="model",
        )
        ax.scatter(
            rel.loc[~thick, "forecast"],
            rel.loc[~thick, "observed"],
            facecolors="white",
            edgecolors="#c2410c",
            zorder=3,
            label=f"thin bin (< {MIN_BIN} cell-days)",
        )
        for _, r in rel.iterrows():
            ax.annotate(
                f"{r['cases']}",
                (r["forecast"], r["observed"]),
                textcoords="offset points",
                xytext=(5, -11),
                fontsize=7,
                color="#c2410c",
            )
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.set_xlabel("forecast probability of orange (share of corrected models)")
    ax.set_ylabel("observed frequency (ERA5 at orange or above)")
    ax.grid(alpha=0.3)
    ax.legend(fontsize=7, loc="upper left")
    title = f"Heat, orange, {heat.span(inp.test)} (numbers: cell-days per bin)"
    ax.set_title(("SYNTHETIC DATA - " if inp.synthetic else "") + title, fontsize=8.5)
    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, format="svg", metadata={"Date": None})
    plt.close(fig)


# --- The card -------------------------------------------------------------------------------


def _row(cells) -> str:
    return "| " + " | ".join(str(c) for c in cells) + " |"


def _n(v, digits: int = 2) -> str:
    return "-" if v is None or pd.isna(v) else f"{v:.{digits}f}"


def _ci(v, rng, digits: int = 2) -> str:
    if v is None or pd.isna(v):
        return "-"
    if rng is None or pd.isna(rng[0]):
        return _n(v, digits)
    return f"{v:.{digits}f} [{rng[0]:.{digits}f}, {rng[1]:.{digits}f}]"


def _pct(v) -> str:
    return "-" if v is None or pd.isna(v) else f"{v:.0%}"


def verdict(result: dict) -> list[str]:
    inp, lv = result["inputs"], result["levels"].set_index("key")
    model = lv.loc["model"]
    diffs = {d["baseline"]: d for d in result["differences"]}
    primary = diffs[PRIMARY]
    events = model[f"{ALERT}_hits"] + model[f"{ALERT}_misses"]
    word = {
        "model better": "**Beats its baseline**",
        "model worse": "**Does not beat its baseline (it is worse)**",
        "not distinguishable": "**Not distinguishable from its baseline**",
        "cannot tell (no events)": "**Cannot be judged**",
    }[primary["verdict"]]
    lines = [
        f"- {word}: orange CSI {_ci(model[f'{ALERT}_csi'], model[f'{ALERT}_csi_range'])} against "
        f"{_n(lv.loc[PRIMARY, f'{ALERT}_csi'])} for the {BASELINES[PRIMARY]} (difference "
        f"{_ci(primary['diff'], primary['range'])}, paired over days) on {heat.span(inp.test)}, "
        f"{events} orange cell-days in {int(model['cases'])}.",
    ]
    worse = [
        BASELINES[b] for b, d in diffs.items() if b != PRIMARY and d["verdict"] == "model worse"
    ]
    better = [
        BASELINES[b] for b, d in diffs.items() if b != PRIMARY and d["verdict"] == "model better"
    ]
    same = [
        BASELINES[b]
        for b, d in diffs.items()
        if b != PRIMARY and d["verdict"] == "not distinguishable"
    ]
    parts = []
    if worse:
        parts.append("worse than " + "; ".join(worse))
    if better:
        parts.append("better than " + "; ".join(better))
    if same:
        parts.append("not distinguishable from " + "; ".join(same))
    if parts:
        lines.append("- Against the other live baselines at orange it is " + ", ".join(parts) + ".")
    far = model[f"{ALERT}_far"]
    skill = result["probability"]["skill"]
    sk = "; ".join(f"{_ci(v, r)} against the {k}" for k, (v, r) in skill.items())
    against = (
        "no warnings to judge"
        if pd.isna(far)
        else ("within" if far <= FAR_TARGET else "above") + f" the {FAR_TARGET:.0%} target"
    )
    lines.append(
        f"- Orange FAR {_ci(far, model[f'{ALERT}_far_range'])} ({against}); Brier skill of the "
        f"probability {sk or '-'}."
    )
    fit = (
        primary["verdict"] == "model better"
        and not worse
        and not pd.isna(far)
        and far <= FAR_TARGET
    )
    lines.append(
        "- Main limit: truth is ERA5 at two city cells, so this is city-scale heat about a day "
        "ahead, not ward-level heat or health outcomes. "
        + (
            "Fit for: city-wide orange heat alerts a day ahead, reviewed by an operator."
            if fit
            else "Fit for: a city-wide heat signal shown with its trust level; not, on this "
            "evidence, for sending orange alerts without an operator's check."
        )
    )
    return lines


def card(result: dict, plot_name: str) -> str:
    inp = result["inputs"]
    model, limits = inp.model, inp.model["thresholds"]
    lv = result["levels"].set_index("key")
    cd = result["cell_days"]
    fitted = [date.fromisoformat(d) for d in model["fitted_on"]]
    events = {x: int(lv.loc["model", f"{x}_hits"] + lv.loc["model", f"{x}_misses"]) for x in LEVELS}
    synthetic = inp.synthetic
    cells = ", ".join(sorted(cd["cell"].unique()))
    title = "# Heat - model card" + (" (SYNTHETIC DEMO - NOT REAL SCORES)" if synthetic else "")
    lines = [
        title,
        "",
        f"Version: {inp.version} · Date: {datetime.now(UTC):%Y-%m-%d} · Command: `{inp.command}`",
        "",
    ]
    if synthetic:
        lines += [
            "> **Every number below comes from made-up data** (`--synthetic`), generated to show "
            "that the backtest and this card run end to end. None of it describes the real heat "
            "model. Run the command in Reproduce on the real data/ folder for the real card.",
            "",
        ]
    lines += [
        "Generated by `models/heat_card.py`; do not edit by hand. The Stage 9 report with the "
        "method choice and the ERA5 trend is [docs/heat.md](../heat.md).",
        "",
        "## Verdict",
        "",
        *verdict(result),
        "",
        "## What it predicts",
        "",
        "- **Target:** the day's highest hourly apparent temperature (Steadman, shade: "
        "AT = T + 0.33 e - 0.70 ws - 4.00, °C) over the IST day, per ward.",
        f"- **Levels:** yellow from {limits['yellow']:.1f} °C, orange from {limits['orange']:.1f} "
        f"°C, red from {limits['red']:.1f} °C: the 90th, 95th and 99th percentiles of ERA5 "
        f"{heat.CLIMATE[0]}-{heat.CLIMATE[1]} over Mumbai. Alerts go from orange.",
        f"- **Forecast:** {heat.CANDIDATES[model['method']]} of ECMWF, GFS and ICON, each "
        "quantile-mapped to ERA5. **Probability:** share of the three corrected models at "
        "orange or above (0, 1/3, 2/3 or 1 per ward).",
        "- **Area and lead:** the 24 BMC wards; the archived forecasts are short-lead (under "
        "about a day). Trust stays fixed at medium (docs/blend.md).",
        "",
        "## Data",
        "",
        *[f"- {note}" for note in inp.data_notes],
        f"- **Truth:** ERA5 daily index in the ward's cell ({cells}). There are no heat "
        "outcome labels (admissions, deaths) in the repository, so a "
        '"hit" means ERA5 reached the level, not that people were harmed.',
        "- Sources, licences and download dates: [docs/data_log.md](../data_log.md).",
        "",
        "## Split",
        "",
        f"- **Fitting period** (the saved model): {heat.span(tuple(fitted))}; the method was "
        "chosen on a validation period inside it (docs/heat.md). Nothing was tuned here.",
        f"- **Test period, fixed on the command line and checked before scoring:** "
        f"{heat.span(inp.test)}: {cd['date'].nunique()} days with all three models, "
        f"{len(cd)} cell-days ({len(result['test_rows'])} ward-days). ERA5 events: yellow or "
        f"above {events['yellow']}, orange or above {events['orange']}, red {events['red']} "
        "cell-days.",
        "- **Forward years:** each year scored with the correction refitted on every archived "
        "day before it; the method stays the saved one.",
        "- **Region holdout:** the correction refitted without one ward group and scored on it: "
        + "; ".join(f"{g} ({len(w)} wards)" for g, w in WARD_GROUPS.items())
        + ".",
        "- **Leakage checks** (the run stops if the first two fail):",
        *[f"  - {c}" for c in result["checks"]],
        "- If the test period overlaps one scored at training (docs/heat.md), it has been looked "
        "at before; this backtest re-scores the saved model and changes nothing in it.",
        "",
        "## Scores",
        "",
        *_scores_section(result),
        "",
        "## Reliability",
        "",
        f"![Reliability of the orange probability]({plot_name})",
        "",
        *_reliability_lines(result),
        "",
        "## Famous events",
        "",
        *_famous_section(result),
        "",
        "## Known limits",
        "",
        *_limits(result),
        "",
        "## Reproduce",
        "",
        f"- `{inp.command}`",
        "- Intervals: 90%, " + f"{forecast.BOOTSTRAP} resamples of whole days, seed {SEED}.",
        f"- Model: {inp.version}"
        + (f", heat.json sha256 {inp.model_sha[:12]}" if inp.model_sha else "")
        + f", created {model.get('created_at', '-')}.",
        f"- Code: git {registry.git_commit() or 'unknown'}.",
        "- MLflow: `python -m models.registry --list` shows the version this card belongs to.",
    ]
    return "\n".join(lines) + "\n"


def _scores_section(result: dict) -> list[str]:
    lv, prob = result["levels"], result["probability"]
    limits = result["inputs"].model["thresholds"]
    lines = [
        f"### Orange (from {limits['orange']:.1f} °C), per cell-day",
        "",
        _row(
            [
                "Forecast",
                "Hits",
                "Misses",
                "False alarms",
                "POD",
                "FAR",
                "CSI",
                "Freq. bias",
                "MAE (°C)",
                "Bias (°C)",
            ]
        ),
        _row(["---"] * 10),
    ]
    for _, r in lv.iterrows():
        lines.append(
            _row(
                [
                    r["method"],
                    r["orange_hits"],
                    r["orange_misses"],
                    r["orange_false"],
                    _ci(r["orange_pod"], r["orange_pod_range"]),
                    _ci(r["orange_far"], r["orange_far_range"]),
                    _ci(r["orange_csi"], r["orange_csi_range"]),
                    _n(r["orange_bias"]),
                    _ci(r["mae"], r["mae_range"]),
                    _n(r["bias_c"]),
                ]
            )
        )
    lines += [
        "",
        "Brackets: 90% interval from resampling whole days. The FAR target is "
        f"{FAR_TARGET:.0%}. ERA5 yesterday is not available live and is a reference only.",
        "",
        "### CSI at each level",
        "",
        _row(["Forecast", *[f"{x.capitalize()} CSI (hits/misses/false)" for x in LEVELS]]),
        _row(["---"] * 4),
    ]
    for _, r in lv.iterrows():
        lines.append(
            _row(
                [
                    r["method"],
                    *[
                        f"{_ci(r[f'{x}_csi'], r[f'{x}_csi_range'])} "
                        f"({r[f'{x}_hits']}/{r[f'{x}_misses']}/{r[f'{x}_false']})"
                        for x in LEVELS
                    ],
                ]
            )
        )
    lines += [
        "",
        "### Orange CSI, model minus each baseline (paired day bootstrap)",
        "",
        _row(["Baseline", "Difference", "Reading"]),
        _row(["---"] * 3),
        *[
            _row([BASELINES[d["baseline"]], _ci(d["diff"], d["range"]), d["verdict"]])
            for d in result["differences"]
        ],
        "",
        f"### Probability of orange ({prob['cases']} cell-days, {prob['events']} events, base "
        f"rate {_pct(prob['base_rate'])})",
        "",
        _row(["Score", "Value", "Note"]),
        _row(["---"] * 3),
        _row(["Brier", _ci(prob["brier"], prob["brier_range"], 3), "lower is better"]),
        *[
            _row([f"Brier skill against the {k}", _ci(v, r), "above 0 beats that climatology"])
            for k, (v, r) in prob["skill"].items()
        ],
        *[
            _row([f"PR-AUC, {k}", _ci(v, r, 3), f"base rate {_pct(prob['base_rate'])}"])
            for k, (v, r) in prob["pr_auc"].items()
        ],
        "",
        "PR-AUC judges ranking only. A quantile map keeps each ward's order, so with the "
        "corrected mean the corrected index and the uncorrected mean rank cell-days almost "
        "alike (they differ only through averaging wards); a correction shows its value in "
        "where the levels fall (the tables above), not here.",
        "",
        "### Warn rate (share of cell-days at orange or above)",
        "",
        _row(["Season", "Cell-days", "ERA5 at orange", "Model warned", "Uncorrected mean warned"]),
        _row(["---"] * 5),
        *[
            _row([r["season"], r["cases"], _pct(r["observed"]), _pct(r["model"]), _pct(r["mean"])])
            for _, r in result["warn"].iterrows()
        ],
        "",
        "### Forward years (correction refitted on all archived days before each year)",
        "",
        _row(
            [
                "Year",
                "Fitted on",
                "Days",
                "Cell-days",
                "Orange events",
                "Hits/misses/false",
                "Model orange CSI",
                "Uncorrected mean CSI",
                "Live persistence CSI",
                "MAE (°C)",
            ]
        ),
        _row(["---"] * 10),
    ]
    for _, r in result["forward"].iterrows():
        if r["train"] is None:
            lines.append(_row([r["year"], "no archived days before or in this year", *["-"] * 8]))
            continue
        lines.append(
            _row(
                [
                    r["year"]
                    if r["last_day"] >= date(r["year"], 12, 31)
                    else f"{r['year']} (to {r['last_day']:%d %b})",
                    f"{r['train'][0]:%b %Y} to {r['train'][1]:%b %Y}",
                    r["days"],
                    r["cases"],
                    r["events"],
                    f"{r['hits']}/{r['misses']}/{r['false']}",
                    _ci(r["csi"], r["csi_range"]),
                    _n(r["mean_csi"]),
                    _n(r["persistence_live_csi"]),
                    _n(r["mae"]),
                ]
            )
        )
    lines += [
        "",
        "### Region holdout (correction refitted without the group, scored on the group)",
        "",
        _row(
            [
                "Held-out group",
                "Wards",
                "ERA5 cells",
                "Cell-days",
                "Orange events",
                "Hits/misses/false",
                "Orange CSI, held out",
                "Orange CSI, saved correction",
                "MAE held out / saved (°C)",
            ]
        ),
        _row(["---"] * 9),
        *[
            _row(
                [
                    r["group"],
                    r["wards"],
                    r["cells"],
                    r["cases"],
                    r["events"],
                    f"{r['hits']}/{r['misses']}/{r['false']}",
                    _ci(r["csi_held"], r["csi_held_range"]),
                    _n(r["csi_pooled"]),
                    f"{_n(r['mae_held'])} / {_n(r['mae_pooled'])}",
                ]
            )
            for _, r in result["region"].iterrows()
        ],
        "",
        "Per group, the wards in one ERA5 cell are averaged; a group spanning both cells scores "
        "two cell-days a day. The truth is the same two ERA5 cells for every group, so this tests "
        "whether the correction transfers between wards' forecast points, not ward-level heat.",
    ]
    return lines


def _reliability_lines(result: dict) -> list[str]:
    rel, prob, cd = result["reliability"], result["probability"], result["cell_days"]
    thin = int((rel["cases"] < MIN_BIN).sum()) if len(rel) else 0
    mean_p = float(cd["prob"].mean())
    lean = "over-forecasts" if mean_p > prob["base_rate"] else "under-forecasts"
    lines = [
        f"- Mean forecast probability {mean_p:.2f} against an observed frequency of "
        f"{prob['base_rate']:.2f} over {len(cd)} cell-days: the probability {lean} orange on "
        "average.",
        f"- Bins with fewer than {MIN_BIN} cell-days are drawn hollow ({thin} of {len(rel)}). "
        "Each ward's probability takes only four values, so cell-day averages cluster near 0, "
        "1/3, 2/3 and 1.",
        "",
        _row(["Bin", "Cell-days", "Mean forecast", "Observed"]),
        _row(["---"] * 4),
        *[
            _row([r["bin"], r["cases"], _n(r["forecast"]), _n(r["observed"])])
            for _, r in rel.iterrows()
        ],
    ]
    return lines


def _famous_section(result: dict) -> list[str]:
    lines = [
        _row(
            [
                "Date",
                "Hazard",
                "What happened",
                "Run",
                "ERA5 max (°C)",
                "Forecast range (°C)",
                "Wards at orange in ERA5",
                "Wards warned (orange+)",
                "Hits/misses/false",
                "Lead time",
            ]
        ),
        _row(["---"] * 10),
    ]
    for _, r in result["famous"].iterrows():
        if not r["found"]:
            lines.append(
                _row(
                    [
                        r["date"].isoformat(),
                        "heat",
                        r["what"],
                        "no archived forecast for this day",
                        *["-"] * 6,
                    ]
                )
            )
            continue
        run = "archived forecast vs ERA5 hindcast, " + (
            "TEST" if r["test"] else "outside the test period"
        )
        lead = "under 1 day" if r["hits"] else ("not warned" if r["observed"] else "-")
        lines.append(
            _row(
                [
                    r["date"].isoformat(),
                    "heat",
                    r["what"],
                    run,
                    _n(r["era5_max"], 1),
                    f"{r['forecast_range'][0]:.1f} to {r['forecast_range'][1]:.1f}",
                    f"{r['observed']} of {r['wards']}",
                    r["warned"],
                    f"{r['hits']}/{r['misses']}/{r['false']}",
                    lead,
                ]
            )
        )
    lines += [
        "",
        "Ward counts follow the two ERA5 cells, so wards move together. Lead time cannot be "
        "measured beyond the short-lead archive (no Previous Runs archive for heat variables "
        "yet). Nothing here is written to the database or sent as an alert.",
    ]
    return lines


def _limits(result: dict) -> list[str]:
    lv = result["levels"].set_index("key")
    events = int(lv.loc["model", "orange_hits"] + lv.loc["model", "orange_misses"])
    base = result["probability"]["base_rate"]
    return [
        f"- **Small sample:** {events} orange cell-days in the test; the intervals above are "
        "wide and a few days can flip a comparison.",
        "- **Truth is a reanalysis at two cells**, slightly inland, not station data or health "
        "outcomes. The western seafront is cooler and breezier than ERA5's cells.",
        "- **Lead:** the archive stitches short-lead runs, so hours late in the day may come from "
        "runs issued that day; a forecast issued the evening before may score lower. Fetching "
        "temperature, humidity and wind from the Previous Runs archive (models/replay.py) would "
        "give a clean issue time and leads of 1-3 days.",
        f"- **Fixed levels and a warming record:** orange is the 95th percentile of 1991-2020 "
        f"(5% of days) but ERA5 reached it on {_pct(base)} of test cell-days. A higher base "
        "rate makes CSI easier to score and the 1991-2020 climatology an easy reference; the "
        "recent climatology is the fairer Brier reference.",
        "- **Night-time heat** (daily minimum) is not scored.",
        "- **What would change the verdict:** a second full test year in the forward table, a "
        "correction fitted by season, a clean day-ahead issue time, or heat-health records to "
        "replace ERA5 as the label.",
    ]


# --- Inputs: real data or synthetic ---------------------------------------------------------


def _add_live_persistence(rows: pd.DataFrame, era5: pd.DataFrame) -> pd.DataFrame:
    """ERA5 from ERA5_DELAY days earlier: the newest ERA5 a run issued the day before has."""

    def lookup(day, cell):
        back = day - heat.ERA5_DELAY
        return era5.at[back, cell] if back in era5.index else np.nan

    rows = rows.copy()
    rows["persistence_live"] = [
        lookup(d, c) for d, c in zip(rows["date"], rows["cell"], strict=True)
    ]
    return rows


def load_real(test: tuple[date, date], forward: list[int], command: str) -> Inputs:
    model = heat.load_model()
    fitted = [date.fromisoformat(d) for d in model["fitted_on"]]
    check_split(model, test)  # fail before loading anything heavy
    last_year = max([test[1].year, *forward])
    last = min(date(last_year, 12, 31), datetime.now(UTC).date() - heat.ERA5_DELAY)
    climate = heat.era5_daily(*heat.CLIMATE)
    recent = heat.era5_daily(recent_span(test)[0].year, last.year)
    rows = heat.table((fitted[0], last), recent, heat.climatology(climate))
    rows = _add_live_persistence(rows, recent)
    span = (rows["date"].min(), rows["date"].max())
    expected = (span[1] - span[0]).days + 1
    notes = [
        f"**Forecasts:** Open-Meteo historical forecast archive (ECMWF IFS 0.25, GFS, ICON), "
        f"{heat.span(span)}: {rows['date'].nunique()} of {expected} days have all three models "
        f"and ERA5; {rows['ward_id'].nunique()} wards.",
        f"**ERA5:** Open-Meteo historical weather API, {heat.CLIMATE[0]} to {last}, two land "
        "cells at 73.00 E.",
    ]
    return Inputs(
        rows=rows,
        climate=climate,
        recent=recent,
        model=model,
        test=test,
        forward=forward,
        version=registry.label("heat", "heat_at"),
        command=command,
        data_notes=notes,
        model_sha=registry.fingerprint([heat.MODEL_PATH]),
    )


SYNTHETIC_CELLS = {"19.00N": 0.0, "19.25N": 0.3}  # made-up offset, degC
SYNTHETIC_NORTH = {"P-N", "P-S", "R-C", "R-N", "R-S", "S", "T"}  # wards put in the 19.25N cell
SYNTHETIC_BIAS = {"ecmwf_ifs025": 0.2, "gfs_seamless": -2.5, "icon_seamless": -0.6}


def synthetic(seed: int = SEED, command: str = "") -> Inputs:
    """A made-up dataset with the real columns: ERA5-like daily index with a seasonal cycle
    (April-May and October peaks, monsoon dip) and a warming trend, three biased noisy
    forecast models per ward, some missing forecast days. For demonstrating the code only."""
    rng = np.random.default_rng(seed)
    days = pd.date_range("1990-01-01", "2026-06-30", freq="D")
    doy = days.day_of_year.to_numpy()
    season = (
        31.0
        + 4.0 * np.exp(-(((doy - 130) / 25.0) ** 2))
        + 3.0 * np.exp(-(((doy - 290) / 18.0) ** 2))
        - 2.0 * np.exp(-(((doy - 210) / 40.0) ** 2))
    )
    trend = 0.04 * (days.year.to_numpy() - 1990)
    noise = np.zeros(len(days))
    shocks = rng.normal(0, 0.8, len(days))
    for i in range(1, len(days)):
        noise[i] = 0.6 * noise[i - 1] + shocks[i]
    era5 = pd.DataFrame(
        {
            c: season + trend + noise + off + rng.normal(0, 0.3, len(days))
            for c, off in SYNTHETIC_CELLS.items()
        },
        index=days.date,
    )
    climate = era5[[heat.CLIMATE[0] <= d.year <= heat.CLIMATE[1] for d in era5.index]]
    clim = heat.climatology(climate)

    wards = [w for members in WARD_GROUPS.values() for w in members]
    cell = {w: "19.25N" if w in SYNTHETIC_NORTH else "19.00N" for w in wards}
    ward_offset = dict(zip(wards, rng.normal(0, 0.2, len(wards)), strict=True))
    archive = [d.date() for d in pd.date_range("2024-02-01", "2026-06-30", freq="D")]
    archive = [d for d in archive if rng.random() > 0.03]  # a few days with no forecast
    parts = []
    for day in archive:
        common = rng.normal(0, 0.6)  # the weather all models get wrong together
        doy_i = min(day.timetuple().tm_yday, 365)
        frame = pd.DataFrame({"ward_id": wards, "cell": [cell[w] for w in wards]})
        frame["era5"] = era5.loc[day, frame["cell"]].to_numpy()
        for m, bias in SYNTHETIC_BIAS.items():
            frame[m] = (
                frame["era5"]
                + bias
                + common
                + frame["ward_id"].map(ward_offset)
                + rng.normal(0, 0.5, len(frame))
            )
        frame["persistence"] = era5.loc[day - timedelta(days=1), frame["cell"]].to_numpy()
        frame["climatology"] = clim.loc[doy_i, frame["cell"]].to_numpy()
        frame["date"] = day
        parts.append(frame)
    rows = pd.concat(parts, ignore_index=True)
    rows["mean"] = rows[heat.MODELS].mean(axis=1)
    rows = _add_live_persistence(rows, era5)

    # Fit the model the way `python -m models.heat --train` does, without saving anything.
    limits = heat.thresholds(climate)
    train = (date(2024, 2, 1), date(2024, 7, 31))
    validate = (date(2024, 8, 1), date(2024, 12, 31))
    first, middle = in_period(rows, train), in_period(rows, validate)
    validation = heat.scores(heat.correct(middle, heat.fit_maps(first)), limits, heat.CANDIDATES)
    method = heat.choose(validation)
    model = {
        "created_at": "synthetic",
        "thresholds": limits,
        "method": method,
        "fitted_on": [train[0].isoformat(), validate[1].isoformat()],
        "maps": heat.fit_maps(pd.concat([first, middle], ignore_index=True)),
    }
    notes = [
        "**SYNTHETIC.** ERA5-like daily index for two cells, 1990 to mid-2026 (seasonal cycle, "
        "warming trend, autocorrelated noise); three forecast models per ward with made-up "
        f"biases and noise, archived from 1 Feb 2024 with about 3% of days missing; seed {seed}. "
        "The thresholds, the method choice and the correction were fitted on it exactly as "
        "`--train` does.",
    ]
    return Inputs(
        rows=rows,
        climate=climate,
        recent=era5,
        model=model,
        test=(date(2025, 1, 1), date(2025, 12, 31)),
        forward=[2025, 2026],
        version="synthetic (no model file, not registered)",
        command=command,
        synthetic=True,
        data_notes=notes,
    )


# --- Entry point (python -m models.heat --card ...) -----------------------------------------


def run(
    path: Path,
    test: tuple[date, date] | None,
    forward: list[int] | None,
    use_synthetic: bool,
    register: bool,
    command: str,
) -> dict:
    path = Path(path)
    if use_synthetic:
        if path.resolve().is_relative_to(CARD_DIR.resolve()):
            raise ValueError(f"a synthetic card must not be written into {CARD_DIR}")
        inp = synthetic(command=command)
        if test:
            inp.test = test
        if forward:
            inp.forward = forward
    else:
        if not test:
            raise ValueError("give the test period: --test START END (after the fitting period)")
        inp = load_real(test, forward or sorted({test[0].year, test[1].year}), command)
    result = backtest(inp)
    plot = path.with_name(f"{path.stem}_reliability.svg")
    plot_reliability(result, plot)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(card(result, plot.name), encoding="utf-8")
    print(f"Wrote {path} and {plot}")
    if register and not use_synthetic:
        _register(result, path, command)
    return result


def _register(result: dict, path: Path, command: str) -> None:
    """Re-index the saved model with this card. A backtest never makes a new version: if the
    files on disk are not the current version, stop and say so."""
    if registry.label("heat").endswith("(unregistered)"):
        print(
            "Not registered: heat.json is not the current MLflow version. Register it with "
            "the training command (it moves the `current` alias) after checking it."
        )
        return
    model = result["levels"].set_index("key").loc["model"]
    version = registry.log(
        "heat",
        params={"backtest_test": [d.isoformat() for d in result["inputs"].test]},
        metrics={
            f"backtest_{k}": model[k] for k in ("mae", "orange_csi", "orange_far", "yellow_csi")
        },
        command=command,
        report=path,
    )
    print(f"heat v{version} re-indexed (files unchanged, no new version)")

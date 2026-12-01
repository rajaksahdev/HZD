"""Heat backtest and model card (Stage 9): how the day-ahead heat forecast would have done had it
been run live, month by month, and the model card written from that.

Why     docs/heat.md scores one split: the correction fitted on Feb-Dec 2024 and scored once on
        2025. One split gives no interval, cannot show how the score moves from month to month,
        and lets the correction learn from ERA5 days that were not published at issue time.
Folds   Rolling origin, one fold per calendar month. Forecasts for month M are issued from the
        day before M starts, when ERA5 reaches only ERA5_DELAY further back. A fold therefore
        learns only from days up to (first day of M) - 1 day - ERA5_DELAY, the embargo, and:
        1. chooses how to combine the three models the way heat.py does (heat.choose), on the
           last VALIDATE_DAYS it may learn from, with the correction fitted on the days before;
        2. refits the correction on everything it may learn from;
        3. forecasts every day of M with the chosen combination ("as deployed").
        The other candidates, the baselines and a correction fitted once on the first fold and
        never refitted ("fitted once", like the model file in use) are scored on the same days.
Scores  Per cell-day, as in heat.py: the wards in one ERA5 cell share one truth. MAE, bias, POD,
        FAR, CSI and frequency bias for yellow and orange. 90% intervals from resampling whole
        weeks (hot spells last days, so days are not independent), and paired differences
        between the deployed forecast and each baseline on the same resamples.
Also    scores by season and by fold; orange spells (runs of orange days in a cell) caught and
        false; reliability and Brier skill of the orange probability (share of the three
        corrected models at orange) against the fold's training base rate.
Baselines  climatology (1991-2020); the uncorrected models; persistence at the live lag (ERA5
        from ERA5_DELAY + 1 day before, the newest ERA5 at issue time); persistence from
        yesterday, which is not available live and is shown only as a reference.

Needs the same data as `python -m models.heat --train` (ERA5 1991 to the end year, Open-Meteo
forecasts from the day before --start). Without data, --describe-only writes the card with
everything except the scores, and --synthetic runs the whole backtest on made-up weather to
check the code. Synthetic output is marked on every page and is never written into docs/.

python -m models.heat_backtest --start 2024-02-01 --end 2025-12-31 --card docs/heat_card.md
python -m models.heat_backtest --describe-only --card docs/heat_card.md
python -m models.heat_backtest --synthetic --card data/demo/heat_card_synthetic.md
"""

import argparse
import json
import math
import sys
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from api.config import ROOT, settings
from models import heat, registry

VALIDATE_DAYS = 90  # the end of each fold's history that the combination is chosen on
MIN_FIT_DAYS = 60  # days the correction needs before those, or the month is not a fold
LIVE_LAG = heat.ERA5_DELAY + timedelta(days=1)  # newest ERA5 day when the forecast is issued
BOOTSTRAP = 1000
INTERVAL = (0.05, 0.95)
LEVELS = ("yellow", "orange")
JSON_PATH = settings.processed_dir / "heat_backtest.json"
REAL_COMMAND = (
    "python -m models.heat_backtest --start 2024-02-01 --end 2025-12-31 --card docs/heat_card.md"
)
DOCS = ROOT / "docs"

DEPLOYED = "deployed"
FROZEN = "frozen"
LIVE_PERSISTENCE = "persistence_live"
METHODS = {
    DEPLOYED: "as deployed (combination re-chosen, correction refitted each month)",
    FROZEN: "fitted once on the first fold's history, never refitted",
    **heat.CANDIDATES,
    **{k: v for k, v in heat.REFERENCE.items() if k != "persistence"},
    LIVE_PERSISTENCE: f"persistence at the live lag (ERA5 {LIVE_LAG.days} days before)",
    "persistence": "persistence (ERA5 yesterday; not available live)",
}
NOT_LIVE = {"persistence"}
BASELINES = [LIVE_PERSISTENCE, "climatology", "ecmwf_ifs025", "mean", FROZEN]
SEASONS = {
    "winter (Dec-Feb)": (12, 1, 2),
    "pre-monsoon (Mar-May)": (3, 4, 5),
    "monsoon (Jun-Sep)": (6, 7, 8, 9),
    "post-monsoon (Oct-Nov)": (10, 11),
}
STATS = ["n", "abs", "err"] + [f"{lv}_{c}" for lv in LEVELS for c in ("hits", "misses", "false")]
SYNTHETIC_BANNER = (
    "> **SYNTHETIC DATA.** Every number on this page comes from made-up weather built to check "
    "the backtest code. None of it says anything about the real heat model."
)


# --- Inputs ---------------------------------------------------------------------------------


def real_inputs(start: date, end: date) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """ERA5 1991-2020 (levels), ERA5 for the backtest years, and the ward-day table."""
    climate = heat.era5_daily(*heat.CLIMATE)
    recent = heat.era5_daily(start.year, end.year)
    rows = heat.table((start, end), recent, heat.climatology(climate))
    return climate, recent, rows


def _bump(doy: np.ndarray, centre: float, width: float) -> np.ndarray:
    return np.exp(-(((doy - centre) / width) ** 2))


def synthetic(
    seed: int = 0, start: date = date(2024, 2, 1), end: date = date(2025, 12, 31)
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Made-up inputs of the same shape as real_inputs, to run the backtest without data.

    Two cells and six wards. The made-up 'ERA5' has a seasonal cycle with peaks in May and
    October, a warming trend and day-to-day persistence. The three made-up 'models' see it
    with different errors: ECMWF close, GFS damped and too cool, ICON with a seasonal bias.
    Some days have no forecast, as happens in the archive."""
    rng = np.random.default_rng(seed)
    days = pd.date_range("1991-01-01", f"{end.year}-12-31", freq="D")
    doy = days.day_of_year.to_numpy().astype(float)
    seasonal = (
        32.5
        + 3.5 * _bump(doy, 130, 28)
        + 3.0 * _bump(doy, 292, 18)
        - 1.5 * _bump(doy, 215, 45)
        - 1.0 * _bump(doy, 15, 35)
        - 1.0 * _bump(doy, 380, 35)
    )
    trend = 0.04 * (days.year.to_numpy() - 1991)

    def ar1(phi: float, sd: float) -> np.ndarray:
        shocks = rng.normal(0, sd, len(days))
        out = np.empty(len(days))
        out[0] = shocks[0]
        for i in range(1, len(days)):
            out[i] = phi * out[i - 1] + shocks[i]
        return out

    common = ar1(0.75, 0.8)
    era5 = pd.DataFrame(
        {
            name: seasonal + trend + common + offset + 0.3 * ar1(0.5, 0.5)
            for name, offset in zip(heat.CELLS, (0.0, -0.4), strict=True)
        },
        index=days.date,
    )
    years = np.array([d.year for d in era5.index])
    climate = era5[(years >= heat.CLIMATE[0]) & (years <= heat.CLIMATE[1])]
    recent = era5[(years >= start.year) & (years <= end.year)]

    names = list(heat.CELLS)
    cells = pd.Series([names[i % 2] for i in range(6)], index=[f"S{i + 1}" for i in range(6)])
    forecasts = {}
    for day in recent.index:
        if not (start <= day <= end) or rng.random() < 0.02:
            continue
        truth = recent.loc[day, cells.values].to_numpy()
        season = math.sin(2 * math.pi * day.timetuple().tm_yday / 365)
        errors = rng.normal(0, 1, 3)
        ward = rng.normal(0, 0.15, (len(cells), 3))
        forecasts[day] = pd.DataFrame(
            np.column_stack(
                [
                    truth + 0.2 + 0.9 * errors[0],
                    34 + 0.7 * (truth - 34) - 2.0 + 1.0 * errors[1],
                    truth - 0.6 + 0.6 * season + 1.2 * errors[2],
                ]
            )
            + ward,
            index=cells.index,
            columns=heat.MODELS,
        )
    rows = heat.table(
        (start, end), recent, heat.climatology(climate), forecasts=forecasts.get, cells=cells
    )
    return climate, recent, rows


def add_live_persistence(rows: pd.DataFrame, era5: pd.DataFrame) -> pd.DataFrame:
    """ERA5 of the ward's cell LIVE_LAG before each day: what persistence could use live."""
    out = rows.copy()
    out[LIVE_PERSISTENCE] = [
        era5.at[d - LIVE_LAG, c] if (d - LIVE_LAG) in era5.index else np.nan
        for d, c in zip(out["date"], out["cell"], strict=True)
    ]
    return out


# --- Folds ----------------------------------------------------------------------------------


def months(first: date, last: date) -> list[tuple[date, date]]:
    out, m = [], date(first.year, first.month, 1)
    while m <= last:
        following = date(m.year + m.month // 12, m.month % 12 + 1, 1)
        out.append((m, following - timedelta(days=1)))
        m = following
    return out


def cutoff(month_start: date) -> date:
    """The last day a fold for this month may learn from (the embargo)."""
    return month_start - timedelta(days=1) - heat.ERA5_DELAY


def orange_probability(rows: pd.DataFrame, maps: dict, limits: dict) -> np.ndarray:
    each = np.column_stack([heat.apply_map(maps[m], rows[m]) for m in heat.MODELS])
    return (each >= limits["orange"]).mean(axis=1)


def base_rate(rows: pd.DataFrame, limit: float) -> float:
    per_cell_day = rows.groupby(["date", "cell"])["era5"].first()
    return float((per_cell_day >= limit).mean())


def fold(rows: pd.DataFrame, month: tuple[date, date], limits: dict) -> tuple | None:
    """One month forecast with only what was known at issue time. None if the month has no
    rows or too little history to choose and fit."""
    last = cutoff(month[0])
    history = rows[rows["date"] <= last]
    test = rows[(rows["date"] >= month[0]) & (rows["date"] <= month[1])]
    if test.empty or history.empty:
        return None
    validate_from = last - timedelta(days=VALIDATE_DAYS - 1)
    inner_fit = history[history["date"] < validate_from]
    inner_val = history[history["date"] >= validate_from]
    if inner_fit["date"].nunique() < MIN_FIT_DAYS or inner_val.empty:
        return None
    validation = heat.scores(
        heat.correct(inner_val, heat.fit_maps(inner_fit)), limits, heat.CANDIDATES
    )
    method = heat.choose(validation)
    maps = heat.fit_maps(history)
    out = heat.correct(test, maps)
    out[DEPLOYED] = out[method]
    out["probability"] = orange_probability(out, maps, limits)
    out["base_rate"] = base_rate(history, limits["orange"])
    out["fold"] = f"{month[0]:%Y-%m}"
    info = {
        "fold": f"{month[0]:%Y-%m}",
        "learned_from": [history["date"].min().isoformat(), history["date"].max().isoformat()],
        "chosen_on": [inner_val["date"].min().isoformat(), inner_val["date"].max().isoformat()],
        "method": method,
        "days": int(test["date"].nunique()),
    }
    return out, info, maps


def run_folds(rows: pd.DataFrame, limits: dict, first_test: date | None = None):
    """Every month from first_test (or the first with enough history) to the last day."""
    first = first_test or rows["date"].min()
    pooled, infos, frozen = [], [], None
    for month in months(first, rows["date"].max()):
        done = fold(rows, month, limits)
        if done is None:
            continue
        out, info, maps = done
        if frozen is None:
            frozen = (info["method"], maps)
        fixed = heat.combine(out, frozen[1])[frozen[0]]
        out[FROZEN] = fixed.to_numpy()
        pooled.append(out)
        infos.append(info)
    if not pooled:
        raise RuntimeError(
            f"no month has {MIN_FIT_DAYS + VALIDATE_DAYS} days of history before it "
            f"(plus the {heat.ERA5_DELAY.days}-day embargo); give a longer period"
        )
    return pd.concat(pooled, ignore_index=True), infos


# --- Scores ---------------------------------------------------------------------------------


def cell_days(pooled: pd.DataFrame) -> pd.DataFrame:
    """Forecasts averaged over the wards in each ERA5 cell, one row per cell-day."""
    keys = [*METHODS, "probability", "base_rate", "era5"]
    out = pooled.groupby(["date", "cell"])[keys].mean().reset_index()
    out["fold"] = pooled.groupby(["date", "cell"])["fold"].first().to_numpy()
    out["week"] = [d - timedelta(days=d.weekday()) for d in out["date"]]
    out["month"] = [d.month for d in out["date"]]
    return out


def block_stats(cells: pd.DataFrame, key: str, limits: dict, weeks: list) -> np.ndarray:
    """Sums per week (rows) of the counts the scores are made of (columns STATS)."""
    err = cells[key] - cells["era5"]
    parts = {"n": np.ones(len(cells)), "abs": err.abs(), "err": err}
    for lv in LEVELS:
        seen, said = cells["era5"] >= limits[lv], cells[key] >= limits[lv]
        parts |= {
            f"{lv}_hits": seen & said,
            f"{lv}_misses": seen & ~said,
            f"{lv}_false": ~seen & said,
        }
    frame = pd.DataFrame({k: np.asarray(v, dtype=float) for k, v in parts.items()})
    frame["week"] = cells["week"].to_numpy()
    return frame.groupby("week")[STATS].sum().reindex(weeks, fill_value=0.0).to_numpy()


def _ratio(a, b):
    a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    return np.divide(a, b, out=np.full(np.broadcast(a, b).shape, np.nan), where=b > 0)


def metrics(totals: np.ndarray) -> dict[str, np.ndarray]:
    """Scores from summed STATS (last axis); works on any leading shape."""
    s = {name: totals[..., i] for i, name in enumerate(STATS)}
    out = {"mae": _ratio(s["abs"], s["n"]), "bias": _ratio(s["err"], s["n"])}
    for lv in LEVELS:
        h, m, f = s[f"{lv}_hits"], s[f"{lv}_misses"], s[f"{lv}_false"]
        out |= {
            f"{lv}_pod": _ratio(h, h + m),
            f"{lv}_far": _ratio(f, h + f),
            f"{lv}_csi": _ratio(h, h + m + f),
            f"{lv}_fbias": _ratio(h + f, h + m),
        }
    return out


def resample_counts(n_blocks: int, seed: int = 0) -> np.ndarray:
    """How often each week is drawn in each of BOOTSTRAP resamples (rows)."""
    rng = np.random.default_rng(seed)
    picks = rng.integers(0, n_blocks, size=(BOOTSTRAP, n_blocks))
    return np.stack([np.bincount(p, minlength=n_blocks) for p in picks]).astype(float)


def _interval(samples: np.ndarray) -> list[float | None]:
    finite = samples[np.isfinite(samples)]
    if finite.size < BOOTSTRAP // 2:  # undefined in most resamples (too few events)
        return [None, None]
    return [float(np.quantile(finite, q)) for q in INTERVAL]


def overall(cells: pd.DataFrame, limits: dict, seed: int = 0) -> tuple[list, list]:
    """Each method's scores with 90% intervals, and the deployed forecast against each
    baseline on the same resampled weeks."""
    weeks = sorted(cells["week"].unique())
    stats = {k: block_stats(cells, k, limits, weeks) for k in METHODS}
    counts = resample_counts(len(weeks), seed)
    point = {k: metrics(s.sum(axis=0)) for k, s in stats.items()}
    boot = {k: metrics(counts @ s) for k, s in stats.items()}
    table = []
    for key, label in METHODS.items():
        totals = stats[key].sum(axis=0)
        row = {"key": key, "method": label, "live": key not in NOT_LIVE}
        row |= {name: _f(v) for name, v in point[key].items()}
        row |= {name: int(totals[STATS.index(name)]) for name in STATS[3:]}
        row["interval"] = {name: _interval(v) for name, v in boot[key].items()}
        table.append(row)
    differences = []
    for base in BASELINES:
        for name, better in (("orange_csi", "higher"), ("mae", "lower")):
            diff = boot[DEPLOYED][name] - boot[base][name]
            low, high = _interval(diff)
            value = _f(point[DEPLOYED][name] - point[base][name])
            differences.append(
                {
                    "baseline": base,
                    "label": METHODS[base],
                    "metric": name,
                    "difference": value,
                    "interval": [low, high],
                    "verdict": verdict(low, high, better),
                }
            )
    return table, differences


def verdict(low, high, better: str) -> str:
    """'better', 'worse' or 'no clear difference' from the interval of deployed - baseline."""
    if low is None or high is None:
        return "too few events to tell"
    if low > 0:
        return "better" if better == "higher" else "worse"
    if high < 0:
        return "worse" if better == "higher" else "better"
    return "no clear difference"


def by_group(cells: pd.DataFrame, limits: dict, groups: dict, keys: list[str]) -> list[dict]:
    """Scores of a few methods on subsets of the cell-days (by season or by fold)."""
    out = []
    for name, mask in groups.items():
        part = cells[mask]
        row = {
            "group": name,
            "cell_days": int(len(part)),
            "observed_orange": int((part["era5"] >= limits["orange"]).sum()),
        }
        if len(part):
            for key in keys:
                weeks = sorted(part["week"].unique())
                totals = block_stats(part, key, limits, weeks).sum(axis=0)
                scored = metrics(totals)
                row[key] = {
                    "mae": _f(scored["mae"]),
                    "bias": _f(scored["bias"]),
                    "orange_csi": _f(scored["orange_csi"]),
                    "yellow_csi": _f(scored["yellow_csi"]),
                    **{
                        c: int(totals[STATS.index(f"orange_{c}")])
                        for c in ("hits", "misses", "false")
                    },
                }
        out.append(row)
    return out


def runs(flags: np.ndarray, dates: list) -> list[list[int]]:
    """Index lists of consecutive-day runs where flags is True (a missing day breaks a run)."""
    out, current = [], []
    for i, flag in enumerate(flags):
        joined = current and (dates[i] - dates[current[-1]]).days == 1
        if flag and joined:
            current.append(i)
        else:
            if current:
                out.append(current)
            current = [i] if flag else []
    if current:
        out.append(current)
    return out


def spells(cells: pd.DataFrame, key: str, limit: float) -> dict:
    """Orange spells: observed ones caught on at least one day, forecast ones with no observed
    orange day in them."""
    observed = caught = forecast = false = 0
    for _, part in cells.sort_values("date").groupby("cell"):
        dates = list(part["date"])
        seen = (part["era5"] >= limit).to_numpy()
        said = (part[key] >= limit).to_numpy()
        for run in runs(seen, dates):
            observed += 1
            caught += bool(said[run].any())
        for run in runs(said, dates):
            forecast += 1
            false += not seen[run].any()
    return {"observed": observed, "caught": caught, "forecast": forecast, "false": false}


def calibration(cells: pd.DataFrame, limit: float) -> dict:
    """Reliability of the orange probability and its Brier skill against the base rate each
    fold saw in training."""
    event = (cells["era5"] >= limit).astype(float).to_numpy()
    prob = cells["probability"].to_numpy()
    ref = cells["base_rate"].to_numpy()
    edges = [-1e-9, 1 / 6, 1 / 2, 5 / 6, 1 + 1e-9]
    names = ["none of 3", "about 1 of 3", "about 2 of 3", "all 3"]
    bins = []
    for name, lo, hi in zip(names, edges[:-1], edges[1:], strict=True):
        inside = (prob > lo) & (prob <= hi)
        bins.append(
            {
                "bin": name,
                "cell_days": int(inside.sum()),
                "mean_probability": _f(prob[inside].mean()) if inside.any() else None,
                "observed_share": _f(event[inside].mean()) if inside.any() else None,
            }
        )
    brier = float(np.mean((prob - event) ** 2))
    brier_ref = float(np.mean((ref - event) ** 2))
    return {
        "bins": bins,
        "brier": brier,
        "brier_reference": brier_ref,
        "skill": _f(1 - brier / brier_ref) if brier_ref > 0 else None,
    }


def _f(value) -> float | None:
    value = float(value)
    return value if math.isfinite(value) else None


# --- The backtest ---------------------------------------------------------------------------


def backtest(
    climate: pd.DataFrame,
    recent: pd.DataFrame,
    rows: pd.DataFrame,
    first_test: date | None = None,
    seed: int = 0,
) -> dict:
    limits = heat.thresholds(climate)
    rows = add_live_persistence(rows, recent)
    needed = [*heat.MODELS, "era5", "persistence", "climatology", LIVE_PERSISTENCE]
    complete = rows.dropna(subset=needed).reset_index(drop=True)
    pooled, folds = run_folds(complete, limits, first_test)
    cells = cell_days(pooled)
    table, differences = overall(cells, limits, seed)
    seasons = {name: cells["month"].isin(m).to_numpy() for name, m in SEASONS.items()}
    per_fold = {f: (cells["fold"] == f).to_numpy() for f in sorted(cells["fold"].unique())}
    group_keys = [DEPLOYED, LIVE_PERSISTENCE, "ecmwf_ifs025"]
    fold_rows = by_group(cells, limits, per_fold, [DEPLOYED])
    for info, scored in zip(folds, fold_rows, strict=True):
        info |= {k: v for k, v in scored.items() if k != "group"}
    return {
        "thresholds": limits,
        "climate_years": list(heat.CLIMATE),
        "scored": [cells["date"].min().isoformat(), cells["date"].max().isoformat()],
        "settings": {
            "validate_days": VALIDATE_DAYS,
            "min_fit_days": MIN_FIT_DAYS,
            "embargo_days": heat.ERA5_DELAY.days + 1,
            "live_lag_days": LIVE_LAG.days,
            "bootstrap": BOOTSTRAP,
            "interval": list(INTERVAL),
            "block": "week (Monday to Sunday)",
            "seed": seed,
        },
        "counts": {
            "folds": len(folds),
            "cell_days": int(len(cells)),
            "ward_days": int(len(pooled)),
            "weeks": int(cells["week"].nunique()),
            "observed_yellow": int((cells["era5"] >= limits["yellow"]).sum()),
            "observed_orange": int((cells["era5"] >= limits["orange"]).sum()),
            "rows_without_baselines": int(len(rows) - len(complete)),
        },
        "folds": folds,
        "chosen": dict(Counter(f["method"] for f in folds)),
        "overall": table,
        "differences": differences,
        "seasons": by_group(cells, limits, seasons, group_keys),
        "spells": [
            {"key": k, "method": METHODS[k], **spells(cells, k, limits["orange"])}
            for k in (DEPLOYED, FROZEN, LIVE_PERSISTENCE, "ecmwf_ifs025", "persistence")
        ],
        "calibration": calibration(cells, limits["orange"]),
    }


def model_info() -> dict | None:
    """The model file in use, if this copy has one."""
    if not heat.MODEL_PATH.exists():
        return None
    saved = json.loads(heat.MODEL_PATH.read_text(encoding="utf-8"))
    return {
        "version": registry.label("heat", "heat_at"),
        "created_at": saved.get("created_at"),
        "method": saved.get("method"),
        "fitted_on": saved.get("fitted_on"),
        "thresholds": saved.get("thresholds"),
    }


# --- The card -------------------------------------------------------------------------------


def _n(value, digits: int = 2, sign: bool = False) -> str:
    if value is None or (isinstance(value, float) and not math.isfinite(value)):
        return "-"
    return f"{value:+.{digits}f}" if sign else f"{value:.{digits}f}"


def _range(pair, digits: int = 2, sign: bool = False) -> str:
    if not pair or pair[0] is None:
        return "-"
    return f"{_n(pair[0], digits, sign)} to {_n(pair[1], digits, sign)}"


def _row(cells: list) -> str:
    return "| " + " | ".join(str(c) for c in cells) + " |"


def _table(header: list[str], rows: list[list]) -> list[str]:
    return [_row(header), _row(["---"] * len(header)), *[_row(r) for r in rows]]


def _season_cell(row: dict, key: str) -> str:
    s = row.get(key)
    if not s:
        return "-"
    caught = f"{s['hits']}/{s['hits'] + s['misses']} caught"
    return f"{caught}, {s['false']} false, CSI {_n(s['orange_csi'])}"


def summary_lines(r: dict) -> list[str]:
    by_key = {row["key"]: row for row in r["overall"]}
    d, c = by_key[DEPLOYED], r["counts"]
    events = d["orange_hits"] + d["orange_misses"]
    lines = [
        f"- **Backtest:** {c['folds']} monthly folds, {r['scored'][0]} to {r['scored'][1]}: "
        f"{c['cell_days']} cell-days, {c['observed_orange']} of them at orange or above in ERA5.",
        f"- **As deployed** (combination re-chosen and correction refitted each month, from data "
        f"published by issue time): off by {_n(d['mae'])} °C on average (90% interval "
        f"{_range(d['interval']['mae'])}), bias {_n(d['bias'], sign=True)} °C. Orange: caught "
        f"{d['orange_hits']} of {events} cell-days with {d['orange_false']} false alarms, CSI "
        f"{_n(d['orange_csi'])} ({_range(d['interval']['orange_csi'])}); it forecast orange "
        f"{_n(d['orange_fbias'])} times as often as it happened.",
    ]
    for diff in r["differences"]:
        if diff["metric"] != "orange_csi":
            continue
        mae = next(
            x
            for x in r["differences"]
            if x["baseline"] == diff["baseline"] and x["metric"] == "mae"
        )
        lines.append(
            f"- **Against {diff['label']}:** orange CSI {_n(diff['difference'], sign=True)} "
            f"({_range(diff['interval'], sign=True)}): {diff['verdict']}; MAE "
            f"{_n(mae['difference'], sign=True)} °C ({_range(mae['interval'], sign=True)}): "
            f"{mae['verdict']}."
        )
    sp = next(s for s in r["spells"] if s["key"] == DEPLOYED)
    lines.append(
        f"- **Orange spells:** {sp['caught']} of {sp['observed']} caught on at least one day; "
        f"{sp['false']} of {sp['forecast']} forecast spells had no orange day."
    )
    cal = r["calibration"]
    lines.append(
        f"- **Probability:** Brier score {_n(cal['brier'], 3)} against "
        f"{_n(cal['brier_reference'], 3)} for the training base rate (skill {_n(cal['skill'])})."
    )
    return lines


def automatic_caveats(r: dict) -> list[str]:
    c, out = r["counts"], []
    if c["observed_orange"] < 30:
        out.append(
            f"Only {c['observed_orange']} orange cell-days were scored: the intervals are wide "
            "and a few more events could change the orange scores a lot."
        )
    if c["folds"] < 12:
        out.append(f"Only {c['folds']} folds: not every season has been forecast even once.")
    empty = [s["group"] for s in r["seasons"] if s["observed_orange"] == 0]
    if empty:
        out.append(
            "No orange day in ERA5 during: " + ", ".join(empty) + ". The orange scores say "
            "nothing about those seasons."
        )
    if len(r["chosen"]) > 1:
        out.append(
            "The combination chosen changed between folds ("
            + ", ".join(f"{heat.CANDIDATES[k]} {v}x" for k, v in sorted(r["chosen"].items()))
            + "): the choice is not stable on this much history."
        )
    by_key = {row["key"]: row for row in r["overall"]}
    if by_key[DEPLOYED]["interval"]["orange_csi"][0] is None:
        out.append("Orange CSI was undefined in too many resamples to give an interval.")
    return out


def results_lines(r: dict, synthetic: bool) -> list[str]:
    s = r["settings"]
    lines = [
        "## Results",
        "",
        *([SYNTHETIC_BANNER, ""] if synthetic else []),
        *summary_lines(r),
        "",
        f"### All methods ({r['scored'][0]} to {r['scored'][1]}, 90% intervals from resampling "
        "whole weeks)",
        "",
    ]
    rows = []
    for row in r["overall"]:
        rows.append(
            [
                row["method"],
                f"{_n(row['mae'])} ({_range(row['interval']['mae'])})",
                _n(row["bias"], sign=True),
                _n(row["yellow_csi"]),
                f"{row['orange_hits']}/{row['orange_hits'] + row['orange_misses']}",
                row["orange_false"],
                f"{_n(row['orange_csi'])} ({_range(row['interval']['orange_csi'])})",
                _n(row["orange_fbias"]),
            ]
        )
    lines += _table(
        [
            "Method",
            "MAE °C (interval)",
            "Bias °C",
            "Yellow CSI",
            "Orange caught",
            "Orange false alarms",
            "Orange CSI (interval)",
            "Orange frequency bias",
        ],
        rows,
    )
    lines += [
        "",
        "### Deployed minus each baseline (same resampled weeks)",
        "",
        *_table(
            ["Baseline", "Score", "Difference", "90% interval", "Deployed is"],
            [
                [
                    x["label"],
                    "orange CSI" if x["metric"] == "orange_csi" else "MAE °C",
                    _n(x["difference"], sign=True),
                    _range(x["interval"], sign=True),
                    x["verdict"],
                ]
                for x in r["differences"]
            ],
        ),
        "",
        "### By season",
        "",
        *_table(
            [
                "Season",
                "Cell-days",
                "Orange in ERA5",
                "Deployed MAE °C",
                "Deployed bias °C",
                "Deployed orange",
                "Persistence at live lag, orange",
                "ECMWF uncorrected, orange",
            ],
            [
                [
                    s["group"],
                    s["cell_days"],
                    s["observed_orange"],
                    _n((s.get(DEPLOYED) or {}).get("mae")),
                    _n((s.get(DEPLOYED) or {}).get("bias"), sign=True),
                    _season_cell(s, DEPLOYED),
                    _season_cell(s, LIVE_PERSISTENCE),
                    _season_cell(s, "ecmwf_ifs025"),
                ]
                for s in r["seasons"]
            ],
        ),
        "",
        "### By fold",
        "",
        "Each month is forecast with a correction learned only from the days listed.",
        "",
        *_table(
            [
                "Month",
                "Learned from",
                "Combination (chosen on)",
                "Cell-days",
                "Orange in ERA5",
                "MAE °C",
                "Orange caught",
                "Orange false alarms",
            ],
            [
                [
                    f["fold"],
                    f"{f['learned_from'][0]} to {f['learned_from'][1]}",
                    f"{heat.CANDIDATES[f['method']]} ({f['chosen_on'][0]} to {f['chosen_on'][1]})",
                    f["cell_days"],
                    f["observed_orange"],
                    _n(f[DEPLOYED]["mae"]),
                    f"{f[DEPLOYED]['hits']}/{f[DEPLOYED]['hits'] + f[DEPLOYED]['misses']}",
                    f[DEPLOYED]["false"],
                ]
                for f in r["folds"]
            ],
        ),
        "",
        "### Orange spells",
        "",
        "A spell is a run of consecutive orange days in one cell. Caught: the forecast reached "
        "orange on at least one of its days. False: a forecast run of orange days with no orange "
        "day in ERA5.",
        "",
        *_table(
            ["Method", "Spells in ERA5", "Caught", "Forecast spells", "False"],
            [
                [x["method"], x["observed"], x["caught"], x["forecast"], x["false"]]
                for x in r["spells"]
            ],
        ),
        "",
        "### Orange probability (share of the three corrected models at orange)",
        "",
        *_table(
            ["Probability", "Cell-days", "Mean probability", "Share at orange in ERA5"],
            [
                [b["bin"], b["cell_days"], _n(b["mean_probability"]), _n(b["observed_share"])]
                for b in r["calibration"]["bins"]
            ],
        ),
        "",
        f"Brier score {_n(r['calibration']['brier'], 3)}; the training base rate of each fold "
        f"scores {_n(r['calibration']['brier_reference'], 3)} (Brier skill "
        f"{_n(r['calibration']['skill'])}; above 0 is better than the base rate). Averaging over "
        "the wards of a cell can put a cell-day between the bins' centres.",
        "",
        f"Settings: {s['bootstrap']} resamples of whole weeks, seed {s['seed']}; combination "
        f"chosen on the last {s['validate_days']} days of history; embargo {s['embargo_days']} "
        f"days; {r['counts']['rows_without_baselines']} ward-days left out for lack of a "
        "baseline value.",
    ]
    return lines


def card(results: dict | None, info: dict | None, command: str, synthetic: bool = False) -> str:
    """The model card as Markdown. Without results, the score sections say how to get them."""
    limits = (results or {}).get("thresholds") or (info or {}).get("thresholds")
    levels = (
        f"yellow from {limits['yellow']:.1f} °C, orange from {limits['orange']:.1f} °C, red from "
        f"{limits['red']:.1f} °C"
        if limits
        else "values set when the model is trained (in data/processed/models/heat.json)"
    )
    pct = ", ".join(f"{k.value} {v}th" for k, v in heat.PERCENTILES.items())
    if synthetic:
        version = "none: synthetic run, no model file used"
    elif info:
        version = (
            f"{info['version']}, trained {info['created_at']}, correction fitted on "
            f"{' to '.join(info['fitted_on'] or [])}, combination: "
            f"{heat.CANDIDATES.get(info['method'], info['method'])}"
        )
    else:
        version = "no model file in this copy (data/ is not present); see docs/heat.md"
    title = "# Model card: heat stress (Stage 9)"
    lines = [
        title + (" - SYNTHETIC TEST OUTPUT" if synthetic else ""),
        "",
        f"Generated by `{command}`. Do not edit by hand.",
        "",
        *([SYNTHETIC_BANNER, ""] if synthetic else []),
        "## Model details",
        "",
        "- **What it gives:** for each of the 24 wards and each local (IST) day, the day-ahead "
        "maximum apparent temperature (°C), a level (green, yellow, orange, red), the share of "
        f"three forecast models at orange or above, and a fixed trust level ({heat.TRUST.value}).",
        "- **Index:** apparent temperature (Steadman 1994, shade version used by the Australian "
        "Bureau of Meteorology), AT = T + 0.33 e - 0.70 ws - 4.00, from 2 m temperature, vapour "
        "pressure and 10 m wind; the highest hourly value in the IST day. Direct sun is not in it.",
        f"- **Levels:** {levels}: the {pct} percentiles of the daily index over Mumbai in ERA5 "
        f"{heat.CLIMATE[0]}-{heat.CLIMATE[1]}. Statistical, not set from health outcomes.",
        "- **Forecast:** ECMWF IFS, GFS and ICON through Open-Meteo, about a day ahead; each "
        f"quantile-mapped to ERA5 ({len(heat.QUANTILES)} quantiles), then combined by one of: "
        + "; ".join(heat.CANDIDATES.values())
        + ". The combination is chosen on a validation period by orange CSI, then yellow CSI, "
        "then MAE.",
        f"- **Version:** {version}.",
        "- **Code:** `models/heat.py` (model and runs), `models/heat_backtest.py` (this card); "
        "tests in `tests/test_heat.py` and `tests/test_heat_backtest.py`. Registered in MLflow "
        "as `heat` (Stage 15).",
        "",
        "## Intended use",
        "",
        "- Decision support for HazardLens operators: a day-ahead, city-scale heat level that "
        "the Stage 13 alert engine turns into alert drafts from orange, which an operator "
        "approves before anything is sent.",
        '- The heat layer of the public map, with the "feels like" maximum per ward.',
        "",
        "## Not for",
        "",
        "- Official heat warnings: those remain with IMD, NDMA and state authorities.",
        "- Differences between wards: the inputs are 10-25 km grids and two ERA5 cells, so "
        "neighbouring wards get nearly the same level.",
        "- A person's own risk, indoor heat, heat in direct sun, or night-time heat.",
        "- Leads beyond about a day, or places outside Mumbai (the levels are local percentiles).",
        "",
        "## Data",
        "",
        f"- **Levels:** ERA5 hourly reanalysis {heat.CLIMATE[0]}-{heat.CLIMATE[1]} (0.25 degree) "
        "through Open-Meteo's historical weather API, at the land cells 19.00 N and 19.25 N, "
        "73.00 E. Each ward takes the nearer.",
        "- **Correction and backtest:** Open-Meteo's archive of short-lead forecasts against "
        "ERA5, from February 2024 (where the ECMWF archive starts).",
        "- **Truth:** ERA5, a reanalysis, not station observations. It is about five days "
        "behind real time, so live scoring and refitting lag by a week.",
        "",
        "## How it is backtested",
        "",
        f"- **Rolling origin, one fold per month.** A month's forecasts learn only from days up "
        f"to {heat.ERA5_DELAY.days + 1} days before the month starts (the newest ERA5 at issue "
        f"time). The combination is chosen on the last {VALIDATE_DAYS} of those days with the "
        "correction fitted on the days before, then the correction is refitted on all of them.",
        "- **As deployed** is that procedure. **Fitted once** keeps the first fold's correction "
        "and combination for every later month, like a model file nobody retrains.",
        "- **Scored per cell-day:** the wards in one ERA5 cell share one truth, so their "
        "forecasts are averaged first.",
        "- **Intervals:** 90%, from resampling whole weeks 1000 times. Hot spells last several "
        "days, so resampling single days would make the intervals too narrow. Differences "
        "against a baseline use the same resamples for both.",
        "- **Baselines:** climatology (1991-2020 mean for the time of year), each model and their "
        f"mean uncorrected, persistence at the live lag (ERA5 {LIVE_LAG.days} days before), and "
        "persistence from yesterday, which cannot be run live and is a reference only.",
        "- **Metrics:** MAE and bias (°C); for yellow and orange: POD (share of events caught), "
        "FAR (share of warnings that were false), CSI (hits / (hits + misses + false alarms)) "
        "and frequency bias (warnings / events); orange spells caught; Brier score of the orange "
        "probability. Orange CSI is the headline score because Stage 13 alerts from orange.",
        "",
    ]
    if results:
        lines += results_lines(results, synthetic)
    else:
        lines += [
            "## Results",
            "",
            "Not yet backtested in this copy: it has no data/ folder. On a copy with the data "
            "(see the README, Stage 9), run:",
            "",
            "```bash",
            REAL_COMMAND,
            "```",
            "",
            "Until then the only real scores are the single split in `docs/heat.md` (correction "
            "fitted on February-December 2024, scored once on 2025, no intervals).",
        ]
    caveats = automatic_caveats(results) if results else []
    lines += [
        "",
        "## Factors",
        "",
        "- **Season:** in ERA5 1991-2020 orange days come mostly in April-June and October "
        "(`docs/heat.md`); the error of the corrected forecast can differ by season (see By "
        "season once scored).",
        "- **Place:** both ERA5 cells sit east of the island city, where afternoons are hotter "
        "and less breezy than on the western seafront.",
        "- **Warming:** the levels are fixed on 1991-2020, and recent years reach orange far "
        "more often than 5% of days (`docs/heat.md`), so alert volume grows with the trend.",
        "- **Missing models:** a day without all three models is not forecast or scored.",
        "",
        "## Ethical considerations",
        "",
        "- A missed hot day can cost health and lives; too many false alarms teach people to "
        "ignore alerts. The backtest reports both, and an operator approves every alert.",
        "- Heat falls unequally: outdoor workers, people under tin roofs and in dense settlements "
        "with little shade feel more than the city-scale index shows. The model cannot see them.",
        "- The levels are percentiles, not health thresholds; they need checking against a heat "
        "action plan and hospital or mortality data before being trusted for decisions.",
        "",
        "## Caveats and recommendations",
        "",
        *[f"- {c}" for c in caveats],
        "- ERA5 as truth: a reanalysis smooths extremes and its trend can partly come from "
        "changes in the observations it takes in.",
        "- Forecasts are about a day ahead; longer leads will score lower and are not tested.",
        "- One correction for the whole year; it probably depends on the season. Fit it by season "
        "once two or more years of archived forecasts are on disk, and rerun this backtest.",
        "- Rerun the backtest whenever the correction is retrained, and compare As deployed with "
        "Fitted once to decide how often to refit.",
        "",
        "## Regenerate",
        "",
        "```bash",
        "python -m models.heat --fetch 1991 2025",
        "python -m pipelines.run --start 2024-01-31 --end 2025-12-31 --sources openmeteo",
        REAL_COMMAND,
        "```",
        "",
        f"The full results (every score and interval) are saved as JSON, by default "
        f"`{JSON_PATH.relative_to(ROOT).as_posix()}`.",
    ]
    return "\n".join(lines) + "\n"


# --- Command line ---------------------------------------------------------------------------


def _in_docs(path: Path) -> bool:
    resolved = path.resolve()
    return resolved == DOCS.resolve() or DOCS.resolve() in resolved.parents


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Heat backtest and model card (Stage 9).")
    parser.add_argument("--start", type=date.fromisoformat, default=date(2024, 2, 1))
    parser.add_argument("--end", type=date.fromisoformat, default=date(2025, 12, 31))
    parser.add_argument(
        "--first-test",
        type=date.fromisoformat,
        help="first month to forecast (default: the first with enough history)",
    )
    parser.add_argument("--card", type=Path, required=True, help="where to write the card")
    parser.add_argument("--json", type=Path, help=f"results file (default {JSON_PATH})")
    parser.add_argument("--synthetic", action="store_true", help="made-up data, to test the code")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument(
        "--describe-only", action="store_true", help="write the card without scores (no data)"
    )
    args = parser.parse_args(argv)
    command = "python -m models.heat_backtest " + " ".join(
        argv if argv is not None else sys.argv[1:]
    )
    if args.synthetic and args.describe_only:
        parser.error("give --synthetic or --describe-only, not both")
    if args.synthetic:
        args.json = args.json or args.card.with_suffix(".json")
        if _in_docs(args.card) or _in_docs(args.json):
            parser.error("synthetic results are never written into docs/")
    if args.describe_only:
        args.card.parent.mkdir(parents=True, exist_ok=True)
        args.card.write_text(card(None, model_info(), command), encoding="utf-8")
        print(f"Wrote {args.card} (no scores: run without --describe-only on real data)")
        return 0

    if args.synthetic:
        climate, recent, rows = synthetic(args.seed, args.start, args.end)
    else:
        try:
            climate, recent, rows = real_inputs(args.start, args.end)
        except (FileNotFoundError, RuntimeError) as exc:
            print(exc)
            return 1
    results = backtest(climate, recent, rows, args.first_test, args.seed)
    results |= {
        "data": "synthetic" if args.synthetic else "real",
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "command": command,
        "git_commit": registry.git_commit(),
    }
    path = args.json or JSON_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(results, indent=1, allow_nan=False), encoding="utf-8")
    info = None if args.synthetic else model_info()
    args.card.parent.mkdir(parents=True, exist_ok=True)
    args.card.write_text(card(results, info, command, args.synthetic), encoding="utf-8")
    if args.synthetic:
        print("SYNTHETIC DATA: these scores test the code and say nothing about the model.")
    print("\n".join(summary_lines(results)))
    print(f"Wrote {args.card} and {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

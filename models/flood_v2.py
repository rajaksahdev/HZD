"""Mumbai flood model v2 (Stage 31): chance of a reported flood per query cell and day, then a
level per res-8 cell.

python -m models.flood_v2 --train            fit on 2005-2014, choose the levels, save
python -m models.flood_v2 --show             what was fitted

Two parts, each small enough for the few flood days there are:

1. **Day part.** A logistic regression on three inputs, with the coefficients kept at zero or
   above (more rain or a higher tide can never lower the chance):
     rain_mm      IMD rain from 08:30 IST on the day to 08:30 the next day (the IMD day D+1,
                  as the Stage 30 harness reads it)
     prior2_mm    IMD rain in the two IMD days before that (08:30 on D-2 to 08:30 on D)
     tide_high_m  the day's highest astronomical tide (models/tide.py)
   Rain enters as log(1 + mm). The model is fitted on the whole city (the highest value over
   Mumbai's six query cells) and applied per query cell.
2. **Cell part.** Height above the nearest drain (HAND p10, Stage 27b): cells at or under
   `h0` m keep the day's level, cells up to `h1` m drop one level, higher cells are never warned.

Labels, June-September 2005-2014 only (the frozen test set starts in 2015, and before 2005 too
little news is online to say that a day had no flooding):
- flood day: a flooded row in labels/flood_events.csv, or `yes` in labels/mumbai_flood_search.csv
  (Stage 31: news searched for every very heavy rain day, 115.6 mm or more);
- left out: a day next to a flood day (reports are often dated a day off), and a very heavy
  rain day nobody searched;
- otherwise a day without a reported flood. That is not proof of no flooding: the model gives
  the chance that flooding is **reported**.

Nothing here imports the evaluation harness (tests/test_evaluation.py): the data are read with
plain SQL, and the last training day is DEV_END, which tests/test_flood_v2.py checks against the
frozen test set (evaluation/testset.yaml).

Levels are cut from out-of-year probabilities (each dev year predicted by a model fitted on the
other dev years): yellow, orange and red at the highest probability that still catches 95%, 80%
and 40% of dev flood days. `h0` and `h1` are the tightest pair that keeps the dev ward-level
flood events caught as often as the Stage 29 HAND steps (5 m, 20 m) do. Nothing from 2015 on is
read when fitting.
"""

import argparse
import json
import sys
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pandas as pd
from scipy.optimize import minimize
from sqlalchemy import text

from api.config import ROOT, settings
from models import tide

SEARCH_CSV = ROOT / "labels" / "mumbai_flood_search.csv"
MODEL_PATH = settings.processed_dir / "models" / "flood_v2.json"
FIRST_DAY = date(2005, 1, 1)
DEV_END = date(2014, 12, 31)  # the frozen test set starts on 2015-01-01
REGION = "mumbai"
SEASON_MONTHS = (6, 7, 8, 9)
FEATURES = ("rain_mm", "prior2_mm", "tide_high_m")
LOG_FEATURES = ("rain_mm", "prior2_mm")
VERY_HEAVY_MM = 115.6
L2 = 1.0
LEVEL_POD = {"yellow": 0.95, "orange": 0.8, "red": 0.4}
HAND_GRID = (1.0, 2.0, 3.0, 5.0, 10.0, 20.0)
RULE_STEPS = (5.0, 20.0)  # replay.baseline LOW_LYING_M, HIGH_M
NO_LEVEL = 99
ORANGE = 2


# --- Features --------------------------------------------------------------------------------


def rain_features(imd: pd.DataFrame, days) -> dict[str, pd.DataFrame]:
    """rain_mm and prior2_mm per event day (rows) and query cell (columns) from the IMD table
    (query_cell, day = IMD day, rain_mm). NaN where an input day is missing (pure)."""
    w = imd.pivot_table(index="day", columns="query_cell", values="rain_mm", aggfunc="first")
    w.index = pd.to_datetime(w.index)
    idx = pd.DatetimeIndex(sorted({pd.Timestamp(d) for d in days}))
    full = pd.date_range(idx.min() - pd.Timedelta(days=2), idx.max() + pd.Timedelta(days=2))
    w = w.reindex(full)
    return {
        "rain_mm": w.shift(-1).reindex(idx),
        "prior2_mm": (w.shift(1) + w).reindex(idx),
    }


def tide_highs(days, model: dict | None = None) -> pd.Series:
    model = model or tide.load_model()
    days = sorted({pd.Timestamp(d).date() for d in days})
    s = tide.daily_high(model, days)
    s.index = pd.to_datetime(s.index)
    return s


def design(values: dict, model: dict) -> np.ndarray:
    """Standardised inputs, columns in FEATURES order; `values` maps feature -> array."""
    cols = []
    for f in FEATURES:
        v = np.asarray(values[f], dtype=float)
        if f in LOG_FEATURES:
            v = np.log1p(np.maximum(v, 0))
        cols.append((v - model["mean"][f]) / model["std"][f])
    return np.stack(cols, axis=-1)


def probability(model: dict, values: dict) -> np.ndarray:
    x = design(values, model)
    z = x @ np.asarray([model["coef"][f] for f in FEATURES]) + model["intercept"]
    return 1 / (1 + np.exp(-z))


# --- Fitting ---------------------------------------------------------------------------------


def fit(table: pd.DataFrame, l2: float = L2) -> dict:
    """Logistic regression with non-negative coefficients (pure). `table` has FEATURES and
    `label` (0/1)."""
    raw = {f: table[f].to_numpy(float) for f in FEATURES}
    trans = {f: (np.log1p(np.maximum(v, 0)) if f in LOG_FEATURES else v) for f, v in raw.items()}
    model = {
        "mean": {f: float(np.mean(v)) for f, v in trans.items()},
        "std": {f: float(np.std(v) or 1.0) for f, v in trans.items()},
    }
    x = design(raw, model)
    y = table["label"].to_numpy(float)

    def loss(theta):
        z = x @ theta[1:] + theta[0]
        p = 1 / (1 + np.exp(-z))
        nll = np.sum(np.logaddexp(0, z) - y * z)
        grad = np.concatenate([[np.sum(p - y)], x.T @ (p - y) + 2 * l2 * theta[1:]])
        return nll + l2 * np.sum(theta[1:] ** 2), grad

    start = np.zeros(len(FEATURES) + 1)
    start[0] = np.log(max(y.mean(), 1e-3) / max(1 - y.mean(), 1e-3))
    bounds = [(None, None)] + [(0.0, None)] * len(FEATURES)
    res = minimize(loss, start, jac=True, method="L-BFGS-B", bounds=bounds)
    model["intercept"] = float(res.x[0])
    model["coef"] = {f: float(c) for f, c in zip(FEATURES, res.x[1:], strict=True)}
    return model


def out_of_year(table: pd.DataFrame, l2: float = L2) -> pd.Series:
    """Each year's probabilities from a model fitted on the other years (pure)."""
    years = pd.to_datetime(table["day"]).dt.year
    out = pd.Series(np.nan, index=table.index)
    for y in sorted(years.unique()):
        held = years == y
        if table.loc[~held, "label"].sum() == 0:
            continue
        m = fit(table[~held], l2)
        out[held] = probability(m, {f: table.loc[held, f] for f in FEATURES})
    return out


def cut(prob: pd.Series, label: pd.Series, pod: float) -> float:
    """The highest probability that still catches `pod` of the flood days (pure)."""
    p = np.sort(prob[label == 1].dropna().to_numpy())[::-1]
    if len(p) == 0:
        return float("nan")
    k = int(np.ceil(pod * len(p))) - 1
    return float(p[min(max(k, 0), len(p) - 1)])


def levels_from(prob: pd.Series, label: pd.Series) -> dict:
    out = {name: cut(prob, label, pod) for name, pod in LEVEL_POD.items()}
    out["orange"] = min(out["orange"], out["red"])
    out["yellow"] = min(out["yellow"], out["orange"])
    return out


def band(p, cuts: dict) -> np.ndarray:
    """0-3 from probabilities; NaN stays NaN (pure)."""
    p = np.asarray(p, dtype=float)
    b = (p >= cuts["yellow"]).astype(float) + (p >= cuts["orange"]) + (p >= cuts["red"])
    return np.where(np.isnan(p), np.nan, b)


def steps(hand_p10_m, h0: float, h1: float) -> np.ndarray:
    """0 at or under h0, 1 up to h1, NO_LEVEL above; a cell without HAND keeps the level."""
    h = np.asarray(hand_p10_m, dtype=float)
    s = np.where(h > h0, 1, 0)
    return np.where(h > h1, NO_LEVEL, s)


def cell_levels(prob_by_query: dict, cells: pd.DataFrame, model: dict) -> np.ndarray:
    """Level per cell from the day's probability per query cell (pure; for replays later)."""
    p = np.array([prob_by_query.get(q, np.nan) for q in cells["query_cell"]], dtype=float)
    b = band(p, model["levels"])
    st = steps(cells["hand_p10_m"], model["hand_steps"]["h0"], model["hand_steps"]["h1"])
    return np.where(np.isnan(b), np.nan, np.maximum(b - st, 0))


# --- Labels ----------------------------------------------------------------------------------


def flood_days(dev_end: date) -> tuple[set[date], set[date]]:
    """Reported flood days up to dev_end, and the days a search covered (pure file reads)."""
    from pipelines import labels

    table = labels.read()
    found = {date.fromisoformat(d) for d in table.loc[table["flooded"] == "1", "date"]}
    search = pd.read_csv(SEARCH_CSV, dtype=str, keep_default_na=False)
    found |= {date.fromisoformat(d) for d in search.loc[search["found"] == "yes", "day"]}
    searched = {date.fromisoformat(d) for d in search["day"]}
    return {d for d in found if d <= dev_end}, {d for d in searched if d <= dev_end}


def label_days(days, city: pd.DataFrame, found: set, searched: set) -> pd.DataFrame:
    """status per day: flood, no_report, next_to_flood, unsearched (pure). `city` has rain_mm
    per day (the highest over the query cells)."""
    near_search = {d + timedelta(days=k) for d in searched | found for k in range(-2, 3)}
    rows = []
    for d in days:
        if d in found:
            status = "flood"
        elif (d - timedelta(days=1)) in found or (d + timedelta(days=1)) in found:
            status = "next_to_flood"
        elif city.loc[pd.Timestamp(d), "rain_mm"] >= VERY_HEAVY_MM and d not in near_search:
            status = "unsearched"
        else:
            status = "no_report"
        rows.append((d, status))
    return pd.DataFrame(rows, columns=["day", "status"])


# --- Training --------------------------------------------------------------------------------


def read_cells(conn) -> pd.DataFrame:
    rows = conn.execute(
        text(
            "SELECT c.cell_id, c.query_cell, c.hand_p10_m FROM cells c JOIN region_cells rc "
            "USING (cell_id) WHERE rc.region_id = :r AND c.res = 8 ORDER BY c.cell_id"
        ),
        {"r": REGION},
    ).fetchall()
    return pd.DataFrame(rows, columns=["cell_id", "query_cell", "hand_p10_m"])


def read_imd(conn, query_cells: list[str]) -> pd.DataFrame:
    rows = conn.execute(
        text(
            "SELECT query_cell, day, rain_mm FROM rain_daily WHERE source = 'imd' "
            "AND query_cell = ANY(:q) AND day <= :end"
        ),
        {"q": query_cells, "end": DEV_END + timedelta(days=2)},
    ).fetchall()
    return pd.DataFrame(rows, columns=["query_cell", "day", "rain_mm"])


def read_flood_events(conn) -> pd.DataFrame:
    """Labelled Mumbai flood events of the dev years and the res-8 cells they touched."""
    rows = conn.execute(
        text(
            "SELECT e.event_id, e.day, ec.cell_id FROM events e JOIN event_cells ec "
            "USING (event_id) WHERE e.region_id = :r AND e.hazard = 'flood' AND e.label = 1 "
            "AND ec.res = 8 AND e.day BETWEEN :a AND :b"
        ),
        {"r": REGION, "a": FIRST_DAY, "b": DEV_END},
    ).fetchall()
    return pd.DataFrame(rows, columns=["event_id", "day", "cell_id"])


def dev_days() -> list[date]:
    return [d.date() for d in pd.date_range(FIRST_DAY, DEV_END) if d.month in SEASON_MONTHS]


def training_table(conn) -> tuple[pd.DataFrame, dict]:
    """City-day table for the dev seasons from FIRST_DAY to DEV_END, with label status."""
    cells = read_cells(conn)
    qcs = sorted(cells["query_cell"].dropna().unique())
    imd = read_imd(conn, qcs)
    dev_end = DEV_END
    days = dev_days()
    rf = rain_features(imd, days)
    city = pd.DataFrame({f: rf[f].max(axis=1, skipna=False) for f in rf})
    city["tide_high_m"] = tide_highs(days)
    found, searched = flood_days(dev_end)
    status = label_days(days, city, found, searched).set_index("day")
    table = city.reset_index(names="day")
    table["day"] = table["day"].dt.date
    table["status"] = table["day"].map(status["status"])
    table = table.dropna(subset=list(FEATURES))
    table["label"] = (table["status"] == "flood").astype(int)
    return table, {"cells": cells, "imd": imd, "found": found}


def choose_steps(cells, imd, events, model: dict) -> dict:
    """Tightest HAND steps (h0, h1) that catch the dev ward-level flood events as often as the
    rule's steps do, at the fitted levels. `events` has event_id, day, cell_id (dev only)."""
    days = sorted(set(events["day"]))
    rf = rain_features(imd, days)
    tides = tide_highs(days)
    pos = {c: i for i, c in enumerate(cells["cell_id"])}
    qc = cells["query_cell"].to_numpy()
    by_day = {}
    for d in days:
        ts_ = pd.Timestamp(d)
        values = {
            "rain_mm": rf["rain_mm"].loc[ts_],
            "prior2_mm": rf["prior2_mm"].loc[ts_],
            "tide_high_m": np.full(rf["rain_mm"].shape[1], tides.loc[ts_]),
        }
        p = pd.Series(probability(model, values), index=rf["rain_mm"].columns)
        by_day[d] = band(p.reindex(qc).to_numpy(), model["levels"])

    def score(h0, h1):
        st = steps(cells["hand_p10_m"], h0, h1)
        hits, shares = [], []
        for (_, d), g in events.groupby(["event_id", "day"]):
            lv = np.maximum(by_day[d] - st, 0)
            idx = [pos[c] for c in g["cell_id"] if c in pos]
            hits.append(bool(np.nanmax(lv[idx]) >= ORANGE) if idx else False)
            shares.append(float(np.nanmean(lv >= ORANGE)))
        return float(np.mean(hits)), float(np.median(shares))

    base_hit, base_share = score(*RULE_STEPS)
    best = {"h0": RULE_STEPS[0], "h1": RULE_STEPS[1], "dev_hit": base_hit, "dev_share": base_share}
    for h0 in HAND_GRID:
        for h1 in HAND_GRID:
            if h1 < h0:
                continue
            hit, share = score(h0, h1)
            if hit >= base_hit and share < best["dev_share"]:
                best = {"h0": h0, "h1": h1, "dev_hit": hit, "dev_share": share}
    best["rule_steps_dev_hit"], best["rule_steps_dev_share"] = base_hit, base_share
    return best


def train(l2: float = L2) -> dict:
    from api.db import engine

    with engine.connect() as conn:
        conn.execute(text("SET TRANSACTION READ ONLY"))
        table, extra = training_table(conn)
        ev = read_flood_events(conn)
    if max(table["day"]) > DEV_END:
        raise AssertionError("a day after DEV_END reached the training table")
    use = table[table["status"].isin(["flood", "no_report"])].reset_index(drop=True)
    model = fit(use, l2)
    oy = out_of_year(use, l2)
    model["levels"] = levels_from(oy, use["label"])
    model["hand_steps"] = choose_steps(extra["cells"], extra["imd"], ev, model)
    flood = use["label"] == 1
    model["training"] = {
        "period": [str(FIRST_DAY), str(DEV_END)],
        "months": list(SEASON_MONTHS),
        "days": int(len(use)),
        "flood_days": int(flood.sum()),
        "left_out": {
            k: int(v)
            for k, v in table["status"].value_counts().items()
            if k not in ("flood", "no_report")
        },
        "ward_events_dev": int(ev["event_id"].nunique()),
        "out_of_year_pod": {
            name: float((oy[flood] >= model["levels"][name]).mean()) for name in LEVEL_POD
        },
        "out_of_year_warn_rate": {
            name: float((oy >= model["levels"][name]).mean()) for name in LEVEL_POD
        },
        "l2": l2,
    }
    model["features"] = list(FEATURES)
    model["fitted_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    return model


def save(model: dict) -> None:
    MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
    body = {k: v for k, v in model.items() if k != "fitted_at"}  # same fit, same file
    MODEL_PATH.write_text(json.dumps(body, indent=1, sort_keys=True), encoding="utf-8")


def load() -> dict:
    if not MODEL_PATH.exists():
        raise FileNotFoundError(f"{MODEL_PATH} not found. Run: python -m models.flood_v2 --train")
    return json.loads(MODEL_PATH.read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m models.flood_v2", description=__doc__)
    parser.add_argument("--train", action="store_true")
    parser.add_argument("--show", action="store_true")
    args = parser.parse_args(argv)
    if args.train:
        model = train()
        save(model)
        print(f"saved {MODEL_PATH}")
    if args.train or args.show:
        print(json.dumps({k: v for k, v in load().items() if k not in ("mean", "std")}, indent=1))
        return 0
    parser.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())

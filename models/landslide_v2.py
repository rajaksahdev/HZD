"""Landslide model v2 for the hill packs (Stage 32a): rain against each place's own normal.

python -m models.landslide_v2 --train      normals, one model per left-out pack, a final model
python -m models.landslide_v2 --show

Stage 30 found that the Stage 15 rain levels, fitted on Maharashtra, catch almost no Himalayan
landslide: the hills see different rain. Here rain is measured against the query cell's own
June-September normal, so one model can serve every pack:

  rain3_ratio   three-day rain / the cell's 99th percentile of three-day rain (2000-2014)
  rain15_ratio  fifteen-day rain / the cell's mean fifteen-day rain (2000-2014)

Both enter as log(1 + ratio) into a logistic regression whose coefficients stay at zero or
above (models/monotone.py). The cell's level is the band cut from the chance, minus the Stage 29
slope step (25 degrees and steeper keep it, 15-25 one lower, flatter never warned): the GSI
susceptibility zonation that should replace the slope step is BLOCKED (NEEDS_FROM_ME item 3).

Rain per pack: IMD in India (day D: IMD days D-1..D+1, as the Stage 30 harness), ERA5 in Nepal
(IST days D-2..D). Normals use June-September 2000-2014 of the same source (Nepal: ERA5
2011-2014, all that is held before the test set).

Labels: every labelled landslide (Stage 28 events) per query cell and day, June-September
2007-2014 (the NASA catalogue starts in 2007; Nepal's BIPAD in 2011). Query cell-days next to a
landslide day are left out (dates are often a day off); the rest count as no landslide, which
the catalogues cannot promise. The chance is that of a **catalogued** landslide.

Region holdout (evaluation/testset.yaml, holdout_folds): for each pack a model is fitted on the
other packs only, and the harness scores each pack with the model that never saw it. Levels
(yellow / orange / red at 95% / 80% / 40% of training landslide days) come from probabilities
that are themselves out of pack: each training pack predicted by a model fitted without it.
Nothing from 2015 on is read; this module never imports the evaluation harness.
"""

import argparse
import json
import sys
from datetime import date, timedelta

import numpy as np
import pandas as pd
from sqlalchemy import text

import regions
from api.config import settings
from models import monotone

MODEL_PATH = settings.processed_dir / "models" / "landslide_v2.json"
REGIONS = (  # evaluation/testset.yaml holdout_folds (tests/test_landslide_v2.py checks)
    "mumbai",
    "uttarakhand_alaknanda",
    "himachal_kullu_mandi",
    "sikkim",
    "wayanad",
    "nepal_bagmati",
)
NORMAL_FROM = date(2000, 1, 1)
TRAIN_FROM = date(2007, 1, 1)
DEV_END = date(2014, 12, 31)  # the frozen test set starts on 2015-01-01
SEASON_MONTHS = (6, 7, 8, 9)
INPUTS = ("rain3_ratio", "rain15_ratio")
LEVEL_POD = {"yellow": 0.95, "orange": 0.8, "red": 0.4}
L2 = 1.0
LOCAL_RED = 1.5  # local rule: red at 1.5 times the cell's 99th percentile


def source_for(pack) -> str:
    return "imd" if pack.country == "IND" else "era5"


# --- Rain sums and normals (pure) ------------------------------------------------------------


def sums(daily: pd.DataFrame, source: str, days) -> dict[str, pd.DataFrame]:
    """rain3 and rain15 per day (rows) and query cell (columns) from a daily table (query_cell,
    day, rain_mm). IMD day D covers 08:30 D-1 to 08:30 D, so event day D's windows end on the
    IMD day D+1; ERA5 days are IST days and end on D. NaN unless every day is there."""
    w = daily.pivot_table(index="day", columns="query_cell", values="rain_mm", aggfunc="first")
    w.index = pd.to_datetime(w.index)
    idx = pd.DatetimeIndex(sorted({pd.Timestamp(d) for d in days}))
    full = pd.date_range(idx.min() - pd.Timedelta(days=16), idx.max() + pd.Timedelta(days=2))
    w = w.reindex(full)
    r3 = w.rolling(3, min_periods=3).sum()
    r15 = w.rolling(15, min_periods=15).sum()
    if source == "imd":
        r3, r15 = r3.shift(-1), r15.shift(-1)
    return {"rain3": r3.reindex(idx), "rain15": r15.reindex(idx)}


def season_days(start: date, end: date) -> list[date]:
    return [d.date() for d in pd.date_range(start, end) if d.month in SEASON_MONTHS]


def normals(daily: pd.DataFrame, source: str) -> pd.DataFrame:
    """Per query cell: 95th and 99th percentile of three-day rain and mean fifteen-day rain over
    June-September NORMAL_FROM..DEV_END (labels are not read)."""
    daily = daily[pd.to_datetime(daily["day"]) <= pd.Timestamp(DEV_END)]
    days = season_days(NORMAL_FROM, DEV_END)
    s = sums(daily, source, days)
    return pd.DataFrame(
        {
            "p95_3": s["rain3"].quantile(0.95),
            "p99_3": s["rain3"].quantile(0.99),
            "mean_15": s["rain15"].mean(),
            "days": s["rain3"].notna().sum(),
        }
    )


def ratios(s: dict, norm: pd.DataFrame) -> dict[str, pd.DataFrame]:
    cols = s["rain3"].columns
    n = norm.reindex(cols)
    return {
        "rain3_ratio": s["rain3"] / n["p99_3"].where(n["p99_3"] > 0).to_numpy(),
        "rain15_ratio": s["rain15"] / n["mean_15"].where(n["mean_15"] > 0).to_numpy(),
    }


def design(r: dict) -> np.ndarray:
    """rows x INPUTS from equal-shaped arrays (any shape), log(1 + ratio)."""
    return np.stack([np.log1p(np.maximum(np.asarray(r[k], float), 0)) for k in INPUTS], -1)


def probability(model: dict, r: dict) -> np.ndarray:
    x = design(r)
    shape = x.shape[:-1]
    p = monotone.predict(model, x.reshape(-1, len(INPUTS)))
    return p.reshape(shape)


def local_band(s: dict, norm: pd.DataFrame) -> np.ndarray:
    """Untrained local rule: yellow from the cell's 95th percentile of three-day rain, orange
    from its 99th, red from 1.5 times the 99th (pure)."""
    n = norm.reindex(s["rain3"].columns)
    v = s["rain3"].to_numpy(float)
    p95, p99 = n["p95_3"].to_numpy(float), n["p99_3"].to_numpy(float)
    b = (v >= p95).astype(float) + (v >= p99) + (v >= LOCAL_RED * p99)
    return np.where(np.isnan(v) | np.isnan(p99), np.nan, b)


# --- Labels and the training table -----------------------------------------------------------


def label_rows(r: dict, positives: set[tuple[str, date]]) -> pd.DataFrame:
    """Long table query_cell, day, inputs, label; cell-days next to a positive are dropped
    (pure)."""
    long = pd.DataFrame({k: v.stack(future_stack=True) for k, v in r.items()}).reset_index(
        names=["day", "query_cell"]
    )
    long["day"] = long["day"].dt.date
    long = long.dropna(subset=list(INPUTS))
    key = list(zip(long["query_cell"], long["day"], strict=True))
    near = {(q, d + timedelta(days=k)) for q, d in positives for k in (-1, 1)}
    long["label"] = [int(k in positives) for k in key]
    keep = [lab == 1 or k not in near for k, lab in zip(key, long["label"], strict=True)]
    return long[keep].reset_index(drop=True)


def read_cells(conn, region: str) -> pd.DataFrame:
    rows = conn.execute(
        text(
            "SELECT c.cell_id, c.query_cell, c.slope_mean_deg FROM cells c JOIN region_cells rc "
            "USING (cell_id) WHERE rc.region_id = :r AND c.res = 8"
        ),
        {"r": region},
    ).fetchall()
    return pd.DataFrame(rows, columns=["cell_id", "query_cell", "slope_mean_deg"])


def read_rain(conn, source: str, query_cells: list[str], end: date) -> pd.DataFrame:
    """Daily rain up to `end` (+2 days for the IMD window): IMD days, or ERA5 IST days with all
    24 hours (as the harness)."""
    if source == "imd":
        sql = (
            "SELECT query_cell, day, rain_mm FROM rain_daily WHERE source = 'imd' "
            "AND query_cell = ANY(:q) AND day <= :end"
        )
    else:
        sql = (
            "SELECT query_cell, day, rain FROM (SELECT query_cell, ((time - interval "
            "'1 microsecond') AT TIME ZONE 'Asia/Kolkata')::date AS day, sum(precip_mm) AS rain, "
            "count(precip_mm) AS hours FROM weather_hourly WHERE source = 'era5' "
            "AND query_cell = ANY(:q) GROUP BY 1, 2) t WHERE hours >= 24 AND day <= :end"
        )
    rows = conn.execute(text(sql), {"q": query_cells, "end": end + timedelta(days=2)}).fetchall()
    return pd.DataFrame(rows, columns=["query_cell", "day", "rain_mm"])


def read_positives(conn, region: str) -> set[tuple[str, date]]:
    """(query cell, day) of labelled landslides from TRAIN_FROM to DEV_END: fine events through
    their res-8 cells, coarse ones through their res-5 query cell."""
    rows = conn.execute(
        text(
            "SELECT DISTINCT c.query_cell, e.day FROM events e JOIN event_cells ec "
            "USING (event_id) JOIN cells c ON c.cell_id = ec.cell_id AND ec.res = 8 "
            "WHERE e.region_id = :r AND e.hazard = 'landslide' AND e.label = 1 "
            "AND e.day BETWEEN :a AND :b "
            "UNION SELECT DISTINCT ec.cell_id, e.day FROM events e JOIN event_cells ec "
            "USING (event_id) WHERE e.region_id = :r AND e.hazard = 'landslide' "
            "AND e.label = 1 AND ec.res = 5 AND e.day BETWEEN :a AND :b"
        ),
        {"r": region, "a": TRAIN_FROM, "b": DEV_END},
    ).fetchall()
    return {(q, d) for q, d in rows if q}


def pack_table(conn, region: str) -> tuple[pd.DataFrame, pd.DataFrame, str]:
    """Training rows and normals of one pack."""
    pack = regions.load(region)
    source = source_for(pack)
    qcs = sorted(read_cells(conn, region)["query_cell"].dropna().unique())
    daily = read_rain(conn, source, qcs, DEV_END)
    norm = normals(daily, source)
    s = sums(daily, source, season_days(TRAIN_FROM, DEV_END))
    rows = label_rows(ratios(s, norm), read_positives(conn, region))
    rows["region"] = region
    return rows, norm, source


# --- Fitting ---------------------------------------------------------------------------------


def fit_rows(rows: pd.DataFrame, l2: float = L2) -> dict:
    return monotone.fit(design({k: rows[k] for k in INPUTS}), rows["label"].to_numpy(), l2)


def out_of_pack(rows: pd.DataFrame, l2: float = L2) -> np.ndarray:
    """Each pack's rows predicted by a model fitted on the other packs (pure)."""
    p = np.full(len(rows), np.nan)
    for region in sorted(rows["region"].unique()):
        held = (rows["region"] == region).to_numpy()
        rest = rows[~held]
        if rest["label"].sum() == 0:
            continue
        m = fit_rows(rest, l2)
        p[held] = monotone.predict(m, design({k: rows.loc[held, k] for k in INPUTS}))
    return p


def levels(prob: np.ndarray, label: np.ndarray) -> dict:
    out = {name: monotone.cut(prob, label, pod) for name, pod in LEVEL_POD.items()}
    out["orange"] = min(out["orange"], out["red"])
    out["yellow"] = min(out["yellow"], out["orange"])
    return out


def fit_with_levels(rows: pd.DataFrame, l2: float = L2) -> dict:
    """A model on these rows, with levels cut from out-of-pack probabilities of the same rows."""
    model = fit_rows(rows, l2)
    oop = out_of_pack(rows, l2)
    lab = rows["label"].to_numpy()
    model["levels"] = levels(oop, lab)
    ok = np.isfinite(oop)
    model["out_of_pack"] = {
        name: {
            "pod": float((oop[ok & (lab == 1)] >= model["levels"][name]).mean()),
            "cell_day_rate": float((oop[ok] >= model["levels"][name]).mean()),
        }
        for name in LEVEL_POD
    }
    model["packs"] = sorted(rows["region"].unique())
    model["positives"] = int(lab.sum())
    return model


def train(l2: float = L2) -> dict:
    from api.db import engine

    tables, norms, sources = [], {}, {}
    with engine.connect() as conn:
        conn.execute(text("SET TRANSACTION READ ONLY"))
        for region in REGIONS:
            rows, norm, source = pack_table(conn, region)
            tables.append(rows)
            norms[region] = norm
            sources[region] = source
    rows = pd.concat(tables, ignore_index=True)
    if max(rows["day"]) > DEV_END:
        raise AssertionError("a day after DEV_END reached the training table")
    folds = {}
    for region in REGIONS:
        folds[region] = fit_with_levels(rows[rows["region"] != region].reset_index(drop=True), l2)
    final = fit_with_levels(rows, l2)
    per_pack = rows.groupby("region")["label"].agg(["sum", "size"])
    return {
        "inputs": list(INPUTS),
        "sources": sources,
        "normals": {
            r: {
                q: {k: (None if pd.isna(v) else float(v)) for k, v in row.items()}
                for q, row in n.iterrows()
            }
            for r, n in norms.items()
        },  # fmt: skip
        "folds": folds,
        "final": final,
        "training": {
            "normals": [str(NORMAL_FROM), str(DEV_END)],
            "labels": [str(TRAIN_FROM), str(DEV_END)],
            "months": list(SEASON_MONTHS),
            "per_pack": {
                r: {"landslide_cell_days": int(v["sum"]), "cell_days": int(v["size"])}
                for r, v in per_pack.iterrows()
            },
            "l2": l2,
        },
    }


def save(model: dict) -> None:
    MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
    MODEL_PATH.write_text(json.dumps(model, indent=1, sort_keys=True), encoding="utf-8")


def load() -> dict:
    if not MODEL_PATH.exists():
        raise FileNotFoundError(f"{MODEL_PATH} not found: python -m models.landslide_v2 --train")
    return json.loads(MODEL_PATH.read_text(encoding="utf-8"))


def normals_frame(model: dict, region: str) -> pd.DataFrame:
    return pd.DataFrame.from_dict(model["normals"][region], orient="index")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m models.landslide_v2", description=__doc__)
    parser.add_argument("--train", action="store_true")
    parser.add_argument("--show", action="store_true")
    args = parser.parse_args(argv)
    if args.train:
        save(train())
        print(f"saved {MODEL_PATH}")
    if args.train or args.show:
        m = load()
        show = {
            "training": m["training"],
            "final": {k: m["final"][k] for k in ("coef", "levels", "out_of_pack", "positives")},
            "folds": {
                r: {k: f[k] for k in ("coef", "levels", "positives")} for r, f in m["folds"].items()
            },
        }
        print(json.dumps(show, indent=1))
        return 0
    parser.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())

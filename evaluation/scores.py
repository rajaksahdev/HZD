"""Scores (pure: tables in, numbers out).

Event day   one pack, hazard and labelled day; a HIT when any cell the events touched is at
            orange or red (orange is where alerts start, Stage 13).
Warned share  the share of the pack's cells at orange or above that day: a hit made by warning
            the whole pack is cheap, so it is reported beside every hit.
Season      every June-September day of the test years: how often the method puts any cell of
            the pack at orange (warn rate), and how many of those days had a labelled event of
            the hazard in the pack within a day (confirmed). Most days have no label either way,
            so an unconfirmed warning is not proven false: the catalogues miss many events.
Cells       Mumbai only: labelled cell-days (flooded, and dry days ruled out) as POD/FAR/CSI.
PR-AUC      how well the method's score (rain, probability) ranks the season's event days above
            the other season days, with the base rate beside it.
Intervals   90%, from resampling whole days (cells on one day are not independent).
"""

import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score

from evaluation.methods import ORANGE, Grid
from models.forecast import scores as pod_far_csi

BOOTSTRAP = 500  # as models.forecast
LEVEL_NAMES = {0: "green", 1: "yellow", 2: "orange", 3: "red"}


def interval(blocks: np.ndarray, stat, seed: int = 0) -> tuple[float, float]:
    """90% interval of stat(sum of resampled blocks); blocks is (n_blocks, k)."""
    blocks = np.asarray(blocks, dtype=float)
    if len(blocks) == 0:
        return float("nan"), float("nan")
    rng = np.random.default_rng(seed)
    picks = rng.integers(0, len(blocks), size=(BOOTSTRAP, len(blocks)))
    values = np.array([stat(blocks[p].sum(axis=0)) for p in picks], dtype=float)
    if np.isnan(values).all():
        return float("nan"), float("nan")
    return float(np.nanquantile(values, 0.05)), float(np.nanquantile(values, 0.95))


def _ratio(a, b) -> float:
    return a / b if b else float("nan")


def event_days(
    grid: Grid, ev: pd.DataFrame, pack_day: pd.DataFrame, cell_pos: dict
) -> pd.DataFrame:
    """One row per labelled day of the grid's hazard. `ev` has day, cell_id, event_id, kind,
    title (already only this hazard's kinds); `cell_pos` maps cell_id -> row in the grid."""
    by_day = pack_day.set_index("day")
    rows = []
    for day, g in ev.groupby("day"):
        idx = np.array(sorted({cell_pos[c] for c in g["cell_id"] if c in cell_pos}), dtype=int)
        lv = grid.levels(day, idx) if len(idx) else np.array([])
        known = len(lv) > 0 and not np.isnan(lv).all()
        top = float(np.nanmax(lv)) if known else np.nan
        pd_row = by_day.loc[day] if day in by_day.index else None
        rows.append(
            {
                "day": day,
                "kinds": ",".join(sorted(set(g["kind"]))),
                "events": g["event_id"].nunique(),
                "title": next((t for t in g["title"] if isinstance(t, str) and t), ""),
                "event_cells": len(idx),
                "max_level": top,
                "cells_orange": int(np.nansum(lv >= ORANGE)) if known else 0,
                "hit": (top >= ORANGE) if known else None,
                "score": grid.unit_score(day, idx) if len(idx) else float("nan"),
                "orange_share": None if pd_row is None else pd_row["orange_share"],
                "orange_people": None if pd_row is None else pd_row["orange_people"],
            }
        )
    return pd.DataFrame(
        rows,
        columns=[
            "day",
            "kinds",
            "events",
            "title",
            "event_cells",
            "max_level",
            "cells_orange",
            "hit",
            "score",
            "orange_share",
            "orange_people",
        ],
    )


def pod(events: pd.DataFrame) -> dict:
    """Share of event days hit, with a day-block interval, and how wide the hits were."""
    known = events[events["hit"].notna()]
    hits = known["hit"].astype(bool)
    blocks = np.column_stack([hits.to_numpy(int), np.ones(len(known))]) if len(known) else []
    lo, hi = interval(blocks, lambda s: _ratio(s[0], s[1]))
    share = known.loc[hits, "orange_share"].astype(float)
    return {
        "event_days": int(len(events)),
        "scored": int(len(known)),
        "no_data": int(len(events) - len(known)),
        "hits": int(hits.sum()),
        "pod": _ratio(int(hits.sum()), len(known)),
        "pod_90": [lo, hi],
        "hit_median_warned_share": float(share.median()) if len(share) else float("nan"),
    }


def season(pack_day: pd.DataFrame, season_days: list, event_days_set: set) -> dict:
    """Warn rate over the season days, and how many warned days had an event within a day."""
    s = pack_day[pack_day["day"].isin(set(season_days))]
    s = s[s["orange_cells"].notna()]
    warned = s[s["orange_cells"] > 0]
    near = {d + pd.Timedelta(days=k).to_pytimedelta() for d in event_days_set for k in (-1, 0, 1)}
    confirmed = int(warned["day"].isin(near).sum())
    return {
        "season_days": int(len(s)),
        "warned_days": int(len(warned)),
        "warn_rate": _ratio(len(warned), len(s)),
        "mean_warned_share": float(s["orange_share"].mean()) if len(s) else float("nan"),
        "confirmed_days": confirmed,
        "confirmed_share": _ratio(confirmed, len(warned)),
    }


def pr_auc(pack_day: pd.DataFrame, season_days: list, event_days_set: set) -> dict:
    s = pack_day[pack_day["day"].isin(set(season_days)) & pack_day["score"].notna()]
    y = s["day"].isin(event_days_set).to_numpy()
    out = {
        "days": int(len(s)),
        "event_days": int(y.sum()),
        "base_rate": _ratio(int(y.sum()), len(s)),
    }
    if y.sum() == 0 or y.all():
        return {**out, "pr_auc": float("nan")}
    return {**out, "pr_auc": float(average_precision_score(y, s["score"].to_numpy(float)))}


def cells(grid: Grid, positives: pd.DataFrame, negatives: pd.DataFrame, cell_pos: dict) -> dict:
    """POD/FAR/CSI on labelled cell-days (day, cell_id), counted per day for the interval."""
    per_day = []
    for label, table in ((1, positives), (0, negatives)):
        for day, g in table.groupby("day"):
            idx = np.array([cell_pos[c] for c in g["cell_id"] if c in cell_pos], dtype=int)
            lv = grid.levels(day, idx)
            lv = lv[~np.isnan(lv)]
            warned = int((lv >= ORANGE).sum())
            if label:
                per_day.append((warned, len(lv) - warned, 0, 0))
            else:
                per_day.append((0, 0, warned, len(lv) - warned))
    blocks = np.array(per_day, dtype=float).reshape(-1, 4)
    h, m, fa, cn = (int(v) for v in blocks.sum(axis=0)) if len(blocks) else (0, 0, 0, 0)
    out = {
        "hits": h,
        "misses": m,
        "false_alarms": fa,
        "correct_no": cn,
        "days": len(blocks),
        **pod_far_csi(h, m, fa),
    }
    out["csi_90"] = list(interval(blocks, lambda s: _ratio(s[0], s[0] + s[1] + s[2])))
    return out


def lead_table(stored: pd.DataFrame, region: str, hazard: str, in_test) -> pd.DataFrame:
    """From the stored Stage 29 forecast replays: level on the event's cells by lead (days)."""
    s = stored[
        (stored["region_id"] == region)
        & (stored["hazard"] == hazard)
        & (stored["mode"] == "forecast")
    ]
    s = s[[in_test(d) for d in s["event_day"]]]
    if s.empty:
        return pd.DataFrame(columns=["event_day", "lead_days", "level", "pack_orange"])
    s = s.groupby(["event_day", "lead_days"], as_index=False).agg(
        max_level=("max_level", "max"), pack_orange=("pack_orange", "max")
    )
    s["level"] = s["max_level"].map(LEVEL_NAMES)
    return s[["event_day", "lead_days", "level", "pack_orange"]]

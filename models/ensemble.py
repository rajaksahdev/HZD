"""Ensemble uncertainty (Stage 33): many rain futures instead of one, and the chance of each level.

python -m models.ensemble --fit                     rain scenarios: fit the error model on 2026
python -m models.ensemble --bootstrap               model spread: refit v2 models on resampled years
python -m models.ensemble --live --pack mumbai      chances from the latest real ensemble (TEST)

**Why scenarios.** Open-Meteo keeps no past ensemble runs, so no labelled event has a real
ensemble. For the past, the one ECMWF run held for each day (Single Runs, `ecmwf_ifs`, 00 UTC) is
turned into N_SCENARIOS rain futures by how wrong such runs were in **the 2026 monsoon**, the one
season after the frozen test set (2015-2025), so nothing scored was used to fit:

1. **Pairs.** For lead L = 1..3 (IMD day R+L for the run of day R; the IMD day ends 03:00 UTC,
   so lead 1 is hours 3-27 of the run), the run's rain f and the observed rain o (IMD real-time
   grids in India, ERA5 summed into the same 03 UTC days in Nepal) per query cell and day.
2. **Error by forecast size.** e = log(1 + o) - log(1 + f), kept per pack, lead and bin of f
   (BIN_EDGES mm; a bin with fewer than MIN_PAIRS pairs joins the one below).
3. **Patterns from real days (Schaake shuffle).** Each 2026 day's errors are turned into ranks
   (0..1) within their bins. Scenario k borrows the ranks of one 2026 run day for every cell and
   lead, so wet and dry errors stay together across neighbouring cells and the three days, as
   they did on a real day. A cell with no rank that day draws one at random.
4. **Scenario.** o_k = exp(log(1 + f) + Q(u_k)) - 1, Q the bin's error quantiles.

Observed rain up to the run's own IMD day R (ended 03:00 UTC, before the 06:00 UTC issue time)
is taken as known; days after it come from the scenario. Each scenario then goes through the
models exactly as observed rain does in the Stage 30 harness:
- flood v2 (Mumbai): rain = IMD day D+1, prior2 = IMD days D-1 and D, the day's high tide;
- landslide v2 (hill packs): rain3 = IMD days D-1..D+1, rain15 = the 15 IMD days to D+1, both
  against the cell's 2000-2014 normal, by the model fitted without the pack (region holdout).
  Nepal uses ERA5 in 03 UTC days here (the harness uses IST days: about 8.5 hours apart).

**Model spread.** `--bootstrap` refits flood v2 on dev years drawn with replacement, and each
pack's landslide v2 fold on the other packs' years drawn the same way (only 2005/2007-2014 rows,
as the originals); the levels stay those of the fitted model. Scenario k is paired with refit k,
so the chance carries both rain and model uncertainty.

The chance of a level is the share of scenarios (or members) at that level or above. Everything
here is TEST and decision support: no alert reads it (Stages 37 and 41 may).
"""

import argparse
import json
import sys
from datetime import UTC, date, datetime, timedelta

import h3
import numpy as np
import pandas as pd
from sqlalchemy import text

import regions
from api.config import settings

N_SCENARIOS = 50
LEADS = (1, 2, 3)
BIN_EDGES = (0.0, 1.0, 5.0, 15.0, 35.0, 65.0, np.inf)  # forecast rain, mm per IMD day
MIN_PAIRS = 30
FIT_SEASON = (date(2026, 6, 1), date(2026, 9, 30))  # after the frozen test set (2015-2025)
TEST_END = date(2025, 12, 31)
THRESHOLDS = {"heavy": 64.5, "very_heavy": 115.6}  # IMD daily classes, mm
SEED = 33
BACK_DAYS = 14  # observed days before the run that rain15 needs at lead 1
ORANGE = 2
NO_LEVEL = 99
# The Stage 29 slope steps (replay/baseline.py). Models never import replay
# (tests/test_replay_cells.py); tests/test_ensemble.py checks these match.
FLAT_DEG, STEEP_DEG = 15.0, 25.0
MODEL = "ecmwf_ifs"
SCENARIO_PATH = settings.processed_dir / "models" / "rain_scenarios.json"
BOOTSTRAP_PATH = settings.processed_dir / "models" / "ensemble_bootstrap.json"
LIVE_DIR = settings.processed_dir / "ensemble"
SAMPLE = {"mumbai": 6}  # query cells per pack held for long runs of days (single_runs --sample)
SAMPLE_HILLS = 4


def sample_size(pack: str) -> int:
    return SAMPLE.get(pack, SAMPLE_HILLS)


# --- IMD days from hourly forecasts (pure) ---------------------------------------------------


def imd_day(t: pd.Series) -> pd.Series:
    """IMD day of hourly values stamped at the END of their hour (UTC)."""
    t = pd.to_datetime(pd.Series(t), utc=True)
    return (
        (t - pd.Timedelta(hours=3, microseconds=1)).dt.floor("D") + pd.Timedelta(days=1)
    ).dt.date


def forecast_days(hourly: pd.DataFrame) -> pd.DataFrame:
    """forecast_runs rows (run_time, query_cell, valid_time, precip_mm) -> run_day, query_cell,
    day, lead, f: the sum over each IMD day whose whole window lies after the run start, kept
    only with all 24 hours."""
    if hourly.empty:
        return pd.DataFrame(columns=["run_day", "query_cell", "day", "lead", "f"])
    h = hourly.copy()
    h["run_time"] = pd.to_datetime(h["run_time"], utc=True)
    h["day"] = imd_day(h["valid_time"])
    g = h.groupby(["run_time", "query_cell", "day"])["precip_mm"].agg(["sum", "count"])
    g = g.reset_index()
    start = pd.to_datetime(g["day"]).dt.tz_localize(UTC) - pd.Timedelta(hours=21)
    g = g[(g["count"] == 24) & (start >= g["run_time"])]
    out = pd.DataFrame(
        {
            "run_day": g["run_time"].dt.date,
            "query_cell": g["query_cell"],
            "day": g["day"],
            "f": g["sum"].astype(float),
        }
    )
    out["lead"] = [(d - r).days for d, r in zip(out["day"], out["run_day"], strict=True)]
    return out[out["lead"].isin(LEADS)].reset_index(drop=True)


def pairs(fc: pd.DataFrame, obs: pd.DataFrame) -> pd.DataFrame:
    """Forecast IMD days joined to the observed (query_cell, day, rain_mm) as `o`."""
    o = obs.rename(columns={"rain_mm": "o"})[["query_cell", "day", "o"]]
    out = fc.merge(o, on=["query_cell", "day"], how="inner")
    return out.dropna(subset=["f", "o"]).reset_index(drop=True)


# --- The error model (pure) ------------------------------------------------------------------


def residual(f, o) -> np.ndarray:
    return np.log1p(np.maximum(np.asarray(o, float), 0)) - np.log1p(
        np.maximum(np.asarray(f, float), 0)
    )


def merged_edges(f: np.ndarray, edges=BIN_EDGES, min_pairs: int = MIN_PAIRS) -> list[float]:
    """BIN_EDGES with every bin of fewer than min_pairs forecasts joined to the one below
    (the lowest joins the one above)."""
    e = list(edges)
    while len(e) > 2:
        counts = np.histogram(f, bins=e)[0]
        small = [i for i, c in enumerate(counts) if c < min_pairs]
        if not small:
            break
        i = small[-1]
        del e[i if i > 0 else 1]  # drop the lower edge of bin i: it joins bin i-1
    return e


def bin_of(f, edges) -> np.ndarray:
    return np.clip(
        np.searchsorted(edges, np.asarray(f, float), side="right") - 1, 0, len(edges) - 2
    )


def fit_errors(p: pd.DataFrame) -> dict:
    """Per lead: bin edges and each bin's sorted residuals (from pairs with lead, f, o)."""
    out = {}
    for lead in LEADS:
        g = p[p["lead"] == lead]
        if g.empty:
            continue
        f, e = g["f"].to_numpy(float), residual(g["f"], g["o"])
        edges = merged_edges(f)
        b = bin_of(f, edges)
        out[str(lead)] = {
            "edges": [float(x) for x in edges],
            "residuals": [np.sort(e[b == i]).round(4).tolist() for i in range(len(edges) - 1)],
            "pairs": int(len(g)),
        }
    return out


def ranks(p: pd.DataFrame, err: dict, seed: int = SEED) -> pd.Series:
    """Each pair's rank (0..1) within its bin's residuals; ties share their block at random."""
    rng = np.random.default_rng(seed)
    u = pd.Series(np.nan, index=p.index)
    for lead, m in err.items():
        sel = p["lead"] == int(lead)
        if not sel.any():
            continue
        g = p[sel]
        b = bin_of(g["f"], m["edges"])
        e = residual(g["f"], g["o"]).round(4)  # as stored by fit_errors
        for i, res in enumerate(m["residuals"]):
            res = np.asarray(res)
            if len(res) == 0:
                continue
            lo = np.searchsorted(res, e - 1e-9, side="left")
            hi = np.searchsorted(res, e + 1e-9, side="right")
            draw = lo + rng.random(len(e)) * np.maximum(hi - lo, 1)
            ui = np.clip(draw / len(res), 0.5 / len(res), 1 - 0.5 / len(res))
            u.loc[g.index[b == i]] = ui[b == i]
    return u


def quantile(err_lead: dict, f: np.ndarray, u: np.ndarray) -> np.ndarray:
    """Q(u) of the bin of each forecast f (arrays broadcast)."""
    f, u = np.broadcast_arrays(np.asarray(f, float), np.asarray(u, float))
    b = bin_of(f, err_lead["edges"])
    out = np.full(f.shape, np.nan)
    for i, res in enumerate(err_lead["residuals"]):
        sel = b == i
        if sel.any() and len(res):
            out[sel] = np.quantile(np.asarray(res), u[sel])
    return out


def templates(p: pd.DataFrame, u: pd.Series) -> dict:
    """run day (ISO) -> {cell: {lead: rank}} from the fitting pairs."""
    out: dict = {}
    for (run, cell, lead), v in zip(
        zip(p["run_day"], p["query_cell"], p["lead"], strict=True), u, strict=True
    ):
        if np.isfinite(v):
            out.setdefault(str(run), {}).setdefault(cell, {})[str(lead)] = round(float(v), 4)
    return out


def nearest(cells: list[str], known: list[str]) -> dict[str, str]:
    """Each cell -> the nearest cell that has ranks (itself when it has)."""
    out = {}
    for c in cells:
        if c in known or not known:
            out[c] = c
            continue
        out[c] = min(known, key=lambda k: (_distance(c, k), k))
    return out


def _distance(a: str, b: str) -> float:
    try:
        return float(h3.grid_distance(a, b))
    except Exception:  # cells too far apart for a grid path: fall back to degrees
        (la, lo), (lb, lob) = h3.cell_to_latlng(a), h3.cell_to_latlng(b)
        return 1e6 + (la - lb) ** 2 + (lo - lob) ** 2


def rank_draws(tmpl: dict, cells: list[str], n: int, seed: int) -> np.ndarray:
    """(n, cells, leads) ranks: scenario k takes one template day's ranks (days drawn without
    replacement while they last); gaps get uniform draws."""
    rng = np.random.default_rng(seed)
    days = sorted(tmpl)
    out = rng.random((n, len(cells), len(LEADS)))
    if not days:
        return out
    picks = rng.permutation(len(days))
    picks = np.concatenate([picks, rng.integers(0, len(days), max(0, n - len(days)))])[:n]
    known = sorted({c for d in days for c in tmpl[d]})
    near = nearest(cells, known)
    for k, i in enumerate(picks):
        day = tmpl[days[i]]
        for j, c in enumerate(cells):
            for li, lead in enumerate(LEADS):
                v = day.get(near[c], {}).get(str(lead))
                if v is not None:
                    out[k, j, li] = v
    return out


def scenarios(err: dict, f: np.ndarray, u: np.ndarray) -> np.ndarray:
    """f (cells, leads) forecast mm, u (n, cells, leads) ranks -> (n, cells, leads) mm."""
    out = np.full(u.shape, np.nan)
    for li, lead in enumerate(LEADS):
        m = err.get(str(lead))
        if m is None:
            continue
        q = quantile(m, f[None, :, li], u[:, :, li])
        out[:, :, li] = np.maximum(np.expm1(np.log1p(np.maximum(f[None, :, li], 0)) + q), 0)
    return np.where(np.isnan(f)[None], np.nan, out)


def chance(values: np.ndarray, threshold: float) -> np.ndarray:
    """Share of members/scenarios (axis 0) at or above the threshold; NaN when all are NaN."""
    v = np.asarray(values, float)
    ok = np.isfinite(v)
    hits = (np.where(ok, v, -np.inf) >= threshold).sum(axis=0)
    n = ok.sum(axis=0)
    return np.where(n > 0, hits / np.maximum(n, 1), np.nan)


# --- Daily paths and model inputs (pure) -----------------------------------------------------


def paths(obs_back: np.ndarray, future: np.ndarray) -> np.ndarray:
    """obs_back (cells, BACK_DAYS+1) observed IMD days R-BACK_DAYS..R, future (n, cells, leads)
    -> (n, cells, BACK_DAYS+1+leads) daily rain, day R at index BACK_DAYS."""
    n = future.shape[0]
    past = np.broadcast_to(obs_back[None], (n, *obs_back.shape))
    return np.concatenate([past, future], axis=2)


def at(path: np.ndarray, lead: int, offset: int = 0) -> np.ndarray:
    """Rain of IMD day R+lead+offset from a path (index BACK_DAYS = day R)."""
    return path[..., BACK_DAYS + lead + offset]


def window(path: np.ndarray, lead: int, length: int) -> np.ndarray:
    """Sum of the `length` IMD days ending R+lead (NaN if any is missing)."""
    end = BACK_DAYS + lead
    return path[..., end - length + 1 : end + 1].sum(axis=-1)


def flood_inputs(path: np.ndarray, lead: int) -> dict:
    """flood v2 inputs for event day D = R+lead-1: rain = IMD day D+1, prior2 = D-1 and D."""
    return {"rain_mm": at(path, lead), "prior2_mm": at(path, lead, -1) + at(path, lead, -2)}


def landslide_inputs(path: np.ndarray, lead: int, p99_3: np.ndarray, mean_15: np.ndarray) -> dict:
    with np.errstate(invalid="ignore", divide="ignore"):
        return {
            "rain3_ratio": window(path, lead, 3) / np.where(p99_3 > 0, p99_3, np.nan),
            "rain15_ratio": window(path, lead, 15) / np.where(mean_15 > 0, mean_15, np.nan),
        }


def landslide_step(slope_deg) -> np.ndarray:
    """As evaluation.methods.landslide_step (the Stage 29 slope steps)."""
    s = np.asarray(slope_deg, dtype=float)
    step = np.where(np.isnan(s) | (s < STEEP_DEG), 1, 0)
    return np.where(s < FLAT_DEG, NO_LEVEL, step)


def levels(band_q: np.ndarray, step_cells: np.ndarray, cell_q: np.ndarray) -> np.ndarray:
    """(n, query cells) bands, res-8 steps and each res-8 cell's query-cell index ->
    (n, res-8 cells) levels; NaN band stays NaN, NO_LEVEL steps never warn."""
    b = band_q[:, cell_q]
    lv = np.maximum(b - step_cells[None, :], 0)
    lv = np.where(step_cells[None, :] >= NO_LEVEL, 0, lv)
    return np.where(np.isnan(b), np.nan, lv)


# --- Model chances for one run (pure given loaded models) ------------------------------------


def flood_bands(path: np.ndarray, lead: int, tide_m: float, model: dict) -> np.ndarray:
    from models import flood_v2 as v2

    x = flood_inputs(path, lead)
    x["tide_high_m"] = np.full(x["rain_mm"].shape, tide_m)
    return v2.band(v2.probability(model, x), model["levels"])


def landslide_bands(path, lead, p99_3, mean_15, fold: dict) -> np.ndarray:
    from models import landslide_v2 as v2
    from models import monotone

    p = v2.probability(fold, landslide_inputs(path, lead, p99_3, mean_15))
    return monotone.band(p, fold["levels"])


def paired(models_: list[dict], base: dict) -> list[dict]:
    """Bootstrap refits wearing the fitted model's levels (and HAND steps)."""
    out = []
    for m in models_:
        mm = dict(m)
        mm["levels"] = base["levels"]
        if "hand_steps" in base:
            mm["hand_steps"] = base["hand_steps"]
        out.append(mm)
    return out


def bands_by_member(path, lead, hazard, ctx: dict, boot: list[dict] | None) -> np.ndarray:
    """(n, query cells) bands; with `boot`, member k is run through refit k (k mod len)."""
    if hazard == "flood":
        one = lambda m, p: flood_bands(p, lead, ctx["tide_m"], m)  # noqa: E731
        base = ctx["model"]
    else:
        one = lambda m, p: landslide_bands(p, lead, ctx["p99_3"], ctx["mean_15"], m)  # noqa: E731
        base = ctx["fold"]
    if not boot:
        return one(base, path)
    return np.stack([one(boot[k % len(boot)], path[k : k + 1])[0] for k in range(len(path))])


# --- Database reads ---------------------------------------------------------------------------


def read_forecast(conn, cells: list[str], start: date, end: date) -> pd.DataFrame:
    rows = conn.execute(
        text(
            "SELECT run_time, query_cell, valid_time, precip_mm FROM forecast_runs "
            "WHERE model = :m AND query_cell = ANY(:q) AND run_time >= :a AND run_time < :b "
            "AND extract(hour FROM run_time AT TIME ZONE 'UTC') = 0"
        ),
        {"m": MODEL, "q": cells, "a": start, "b": end + timedelta(days=1)},
    ).fetchall()
    return pd.DataFrame(rows, columns=["run_time", "query_cell", "valid_time", "precip_mm"])


def obs_source(pack, day: date) -> str:
    if pack.country != "IND":
        return "era5"
    return "imd" if day <= TEST_END or day.year < datetime.now(UTC).year else "imd_rt"


def read_obs(conn, pack, cells: list[str], start: date, end: date) -> pd.DataFrame:
    """Observed IMD days (query_cell, day, rain_mm): IMD (finished years) or IMD real-time in
    India, ERA5 summed into 03 UTC days with all 24 hours in Nepal."""
    if pack.country != "IND":
        sql = (
            "SELECT query_cell, day, rain FROM (SELECT query_cell, ((time - interval "
            "'3 hours 1 microsecond') AT TIME ZONE 'UTC')::date + 1 AS day, sum(precip_mm) "
            "AS rain, count(precip_mm) AS hours FROM weather_hourly WHERE source = 'era5' "
            "AND query_cell = ANY(:q) AND time > :a AND time <= :b + interval '1 day 3 hours' "
            "GROUP BY 1, 2) t WHERE hours = 24 AND day BETWEEN :a AND :b"
        )
        rows = conn.execute(text(sql), {"q": cells, "a": start, "b": end}).fetchall()
    else:
        rows = []
        for src in sorted({obs_source(pack, start), obs_source(pack, end)}):
            rows += conn.execute(
                text(
                    "SELECT query_cell, day, rain_mm FROM rain_daily WHERE source = :s "
                    "AND query_cell = ANY(:q) AND day BETWEEN :a AND :b"
                ),
                {"s": src, "q": cells, "a": start, "b": end},
            ).fetchall()
    df = pd.DataFrame(rows, columns=["query_cell", "day", "rain_mm"])
    return df.drop_duplicates(["query_cell", "day"], keep="last")


def read_res8(conn, region: str) -> pd.DataFrame:
    rows = conn.execute(
        text(
            "SELECT c.cell_id, c.query_cell, c.hand_p10_m, c.slope_mean_deg FROM cells c "
            "JOIN region_cells rc USING (cell_id) WHERE rc.region_id = :r AND c.res = 8"
        ),
        {"r": region},
    ).fetchall()
    return pd.DataFrame(rows, columns=["cell_id", "query_cell", "hand_p10_m", "slope_mean_deg"])


def sample_cells(pack: str) -> list[str]:
    from api.db import engine
    from pipelines.sources import single_runs

    return sorted(single_runs.sample_cells(pack, sample_size(pack), engine))


# --- Fitting the scenarios on 2026 -------------------------------------------------------------


def fit(packs=None) -> dict:
    from api.db import engine

    out = {"fit_season": [str(d) for d in FIT_SEASON], "model": MODEL, "packs": {}}
    with engine.connect() as conn:
        conn.execute(text("SET TRANSACTION READ ONLY"))
        for name in packs or regions.names():
            pack = regions.load(name)
            cells = sample_cells(name)
            a, b = FIT_SEASON
            fc = forecast_days(read_forecast(conn, cells, a, b))
            obs = read_obs(conn, pack, cells, a, b + timedelta(days=max(LEADS)))
            p = pairs(fc, obs)
            if p.empty:
                out["packs"][name] = {"error": "no pairs: fetch single_runs and observed 2026"}
                continue
            if max(p["day"]) <= TEST_END:
                raise AssertionError("a test-period day reached the scenario fit")
            err = fit_errors(p)
            u = ranks(p, err)
            out["packs"][name] = {
                "cells": cells,
                "observed": obs_source(pack, b),
                "runs": int(p["run_day"].nunique()),
                "errors": err,
                "templates": templates(p, u),
            }
    return out


def save_json(obj: dict, path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, sort_keys=True), encoding="utf-8")


def load_json(path, hint: str) -> dict:
    if not path.exists():
        raise FileNotFoundError(f"{path} not found: python -m models.ensemble {hint}")
    return json.loads(path.read_text(encoding="utf-8"))


def run_scenarios(fitted: dict, pack: str, cells: list[str], f: np.ndarray, run: date):
    """N_SCENARIOS futures (n, cells, leads) for one run's forecast f (cells, leads)."""
    m = fitted["packs"][pack]
    u = rank_draws(m["templates"], cells, N_SCENARIOS, SEED + run.toordinal())
    return scenarios(m["errors"], f, u)


# --- Bootstrap refits --------------------------------------------------------------------------


def year_draws(years: np.ndarray, b: int, seed: int) -> list[np.ndarray]:
    """b resamples of whole years (with replacement), as row masks' index arrays (pure)."""
    rng = np.random.default_rng(seed)
    uniq = np.unique(years)
    out = []
    for _ in range(b):
        pick = rng.choice(uniq, size=len(uniq), replace=True)
        out.append(np.concatenate([np.flatnonzero(years == y) for y in pick]))
    return out


def bootstrap(b: int = N_SCENARIOS) -> dict:
    from api.db import engine
    from models import flood_v2, landslide_v2, monotone

    out = {"b": b, "seed": SEED, "flood_v2": [], "landslide_v2": {}}
    with engine.connect() as conn:
        conn.execute(text("SET TRANSACTION READ ONLY"))
        table, _ = flood_v2.training_table(conn)
        rows = {r: landslide_v2.pack_table(conn, r)[0] for r in landslide_v2.REGIONS}
    use = table[table["status"].isin(["flood", "no_report"])].reset_index(drop=True)
    years = pd.to_datetime(use["day"]).dt.year.to_numpy()
    for idx in year_draws(years, b, SEED):
        if use["label"].to_numpy()[idx].sum() == 0:
            continue
        m = flood_v2.fit(use.iloc[idx].reset_index(drop=True))
        out["flood_v2"].append({k: m[k] for k in ("mean", "std", "coef", "intercept")})
    for pack in landslide_v2.REGIONS:
        rest = pd.concat([v for r, v in rows.items() if r != pack], ignore_index=True)
        yrs = pd.to_datetime(rest["day"]).dt.year.to_numpy()
        fits = []
        for idx in year_draws(yrs, b, SEED + 1):
            sub = rest.iloc[idx]
            if sub["label"].sum() == 0:
                continue
            x = landslide_v2.design({k: sub[k] for k in landslide_v2.INPUTS})
            fits.append(monotone.fit(x, sub["label"].to_numpy(), landslide_v2.L2))
        out["landslide_v2"][pack] = fits
    return out


# --- Live: chances from the latest stored ensemble run -------------------------------------------


def read_members(conn, cells: list[str]) -> pd.DataFrame:
    """Every member of each model's latest stored run for these cells."""
    rows = conn.execute(
        text(
            "WITH last AS (SELECT model, max(run_time) AS run_time FROM forecast_member_days "
            "WHERE query_cell = ANY(:q) GROUP BY model) "
            "SELECT f.model, f.run_time, f.member, f.query_cell, f.day, f.rain_mm "
            "FROM forecast_member_days f JOIN last USING (model, run_time) "
            "WHERE f.query_cell = ANY(:q)"
        ),
        {"q": cells},
    ).fetchall()
    return pd.DataFrame(rows, columns=["model", "run_time", "member", "query_cell", "day", "mm"])


def live(pack_name: str) -> dict:
    """Chances per query cell and IMD day from the latest real ensemble (both models' members
    pooled, uncorrected), and per res-8 cell of orange or worse where past rain is held."""
    from api.db import engine
    from models import flood_v2, landslide_v2

    pack = regions.load(pack_name)
    with engine.connect() as conn:
        res8 = read_res8(conn, pack_name)
        cells = sorted(res8["query_cell"].dropna().unique())
        mem = read_members(conn, cells)
        if mem.empty:
            raise SystemExit("no ensemble held: python -m pipelines.sources.ensemble")
        run = pd.to_datetime(mem["run_time"]).min()
        run_day = (run + pd.Timedelta(hours=21)).date()  # the IMD day the run starts in
        obs = read_obs(conn, pack, cells, run_day - timedelta(days=BACK_DAYS), run_day)
    mem["key"] = mem["model"] + "/" + mem["member"].astype(str)
    days = [run_day + timedelta(days=lead) for lead in LEADS]
    wide = mem.pivot_table(index="key", columns=["query_cell", "day"], values="mm")
    fut = np.full((len(wide), len(cells), len(LEADS)), np.nan)
    for j, c in enumerate(cells):
        for li, d in enumerate(days):
            if (c, d) in wide.columns:
                fut[:, j, li] = wide[(c, d)].to_numpy(float)
    out = {
        "test": True,
        "pack": pack_name,
        "runs": {m: str(t) for m, t in mem.groupby("model")["run_time"].max().items()},
        "members": int(len(wide)),
        "days": [str(d) for d in days],
        "rain_chance": {
            name: {
                c: [round(float(x), 3) for x in chance(fut[:, j], thr)] for j, c in enumerate(cells)
            }  # fmt: skip
            for name, thr in THRESHOLDS.items()
        },
        "median_mm": {
            c: [round(float(x), 1) for x in np.nanmedian(fut[:, j], 0)] for j, c in enumerate(cells)
        },  # fmt: skip
        "note": "raw members, not corrected against IMD; decision support only, TEST",
    }
    w = obs.pivot_table(index="day", columns="query_cell", values="rain_mm").reindex(
        [run_day - timedelta(days=k) for k in range(BACK_DAYS, -1, -1)]
    )
    back = np.stack([w[c].to_numpy(float) if c in w else np.full(len(w), np.nan) for c in cells])
    if np.isnan(back[:, -3:]).any():
        out["orange_chance"] = None
        out["orange_note"] = "observed rain of the last days is not held (imd_rt / era5)"
        return out
    path = paths(back, fut)
    qidx = {c: j for j, c in enumerate(cells)}
    cell_q = res8["query_cell"].map(qidx).to_numpy()
    if pack_name == "mumbai":
        model = flood_v2.load()
        hs = model["hand_steps"]
        st = flood_v2.steps(res8["hand_p10_m"], hs["h0"], hs["h1"])
        tides = flood_v2.tide_highs([d - timedelta(days=1) for d in days])  # event days D
        get = lambda lead: flood_bands(path, lead, float(tides.iloc[lead - 1]), model)  # noqa: E731
    else:
        model = landslide_v2.load()
        norm = landslide_v2.normals_frame(model, pack_name).reindex(cells)
        st = landslide_step(res8["slope_mean_deg"])
        p99, m15 = norm["p99_3"].to_numpy(float), norm["mean_15"].to_numpy(float)
        get = lambda lead: landslide_bands(path, lead, p99, m15, model["final"])  # noqa: E731
    out["orange_chance"] = {}
    for lead, d in zip(LEADS, days, strict=True):
        lv = levels(get(lead), np.asarray(st, float), cell_q)
        ch = chance(lv, ORANGE)
        out["orange_chance"][str(d - timedelta(days=1))] = {
            "cells_50pct": int((ch >= 0.5).sum()),
            "cells_any": int((ch > 0).sum()),
            "max": round(float(np.nanmax(ch)), 3) if np.isfinite(ch).any() else None,
        }
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m models.ensemble", description=__doc__)
    parser.add_argument("--fit", action="store_true", help="fit the rain scenarios on 2026")
    parser.add_argument("--bootstrap", action="store_true", help="refit v2 models on resamples")
    parser.add_argument("--live", action="store_true", help="chances from the latest ensemble")
    parser.add_argument("--pack", choices=regions.names(), default="mumbai")
    args = parser.parse_args(argv)
    if args.fit:
        fitted = fit()
        save_json(fitted, SCENARIO_PATH)
        for name, m in fitted["packs"].items():
            if "error" in m:
                print(f"{name}: {m['error']}")
                continue
            bins = {k: len(v["edges"]) - 1 for k, v in m["errors"].items()}
            pairs_n = {k: v["pairs"] for k, v in m["errors"].items()}
            print(f"{name}: {m['runs']} runs, pairs {pairs_n}, bins {bins}, {m['observed']}")
        print(f"saved {SCENARIO_PATH}")
    if args.bootstrap:
        boot = bootstrap()
        save_json(boot, BOOTSTRAP_PATH)
        print(f"flood_v2 refits {len(boot['flood_v2'])}; landslide_v2 refits "
              f"{ {k: len(v) for k, v in boot['landslide_v2'].items()} }")  # fmt: skip
        print(f"saved {BOOTSTRAP_PATH}")
    if args.live:
        out = live(args.pack)
        LIVE_DIR.mkdir(parents=True, exist_ok=True)
        stamp = min(out["runs"].values())[:13].replace(" ", "T").replace(":", "")
        path = LIVE_DIR / f"{args.pack}_{stamp}.json"
        path.write_text(json.dumps(out, indent=1), encoding="utf-8")
        print(json.dumps({k: v for k, v in out.items() if k not in ("rain_chance", "median_mm")},
                         indent=1))  # fmt: skip
        print(f"saved {path} (TEST)")
    if not (args.fit or args.bootstrap or args.live):
        parser.print_help()
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

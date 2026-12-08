"""Stage 33: score the rain scenarios and the chances they give, on the 2024 and 2025 monsoons.

python -m evaluation.ensemble          writes docs/model_cards/ensemble_uncertainty.md
(also run by python -m evaluation --card all, once models/ensemble.py has been fitted)

Only June-September 2024 and 2025 can be scored: Single Runs hold ECMWF runs from May 2024, and
the frozen test set ends in 2025. The scenarios were fitted on 2026 (models/ensemble.py), so
these two seasons are out of sample. Cells: the sampled query cells per pack (all six in Mumbai,
four in each hill pack; pipelines.sources.single_runs.sample_cells).

1. **Rain.** For every run, sampled cell and lead 1-3: the chance of a heavy (64.5 mm) and very
   heavy (115.6 mm) IMD day from (a) the single run (0 or 1), (b) the 50 scenarios, (c) the
   pack's June-September frequency in 2000-2014 (climatology). Brier score, skill against
   climatology, reliability, and the CRPS of the rain amount (the single run's is its absolute
   error). Truth: IMD (finished years) in India, ERA5 in 03 UTC days in Nepal.
2. **Levels.** On the labelled event days of 2024-2025 in the sampled cells (flood v2 in Mumbai,
   landslide v2 in the hill packs, as in the harness): orange or worse on the event's cells from
   observed rain (the harness's perfect forecast), from the single run, and the chance from the
   scenarios with and without model refits. Beside it, the share of all season days on which
   any sampled cell is at orange (single run) or has a chance of at least 50%.
Intervals: 90%, resampling whole days (evaluation.scores.interval).
"""

import sys
from datetime import date, timedelta

import numpy as np
import pandas as pd
from sqlalchemy import text

import regions
from evaluation import card, data, scores
from models import ensemble as ens

SEASONS = ((date(2024, 6, 1), date(2024, 9, 30)), (date(2025, 6, 1), date(2025, 9, 30)))
CLIM = (date(2000, 1, 1), date(2014, 12, 31))
REL_BINS = (0.0, 0.1, 0.3, 0.5, 0.7, 0.9, 1.0001)
HAZARD = {"mumbai": "flood"}  # others: landslide
KINDS = {"flood": ("flood", "flash_flood", "glof"), "landslide": ("landslide",)}
COMMAND = "python -m evaluation.ensemble"


# --- Pure scores ---------------------------------------------------------------------------------


def brier(p, y) -> float:
    p, y = np.asarray(p, float), np.asarray(y, float)
    return float(np.mean((p - y) ** 2)) if len(p) else float("nan")


def crps_members(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """CRPS of an ensemble (members on axis 0) against y: E|X-y| - E|X-X'|/2 (pure)."""
    x = np.asarray(x, float)
    a = np.mean(np.abs(x - y[None]), axis=0)
    xs = np.sort(x, axis=0)
    n = x.shape[0]
    k = np.arange(1, n + 1).reshape((n,) + (1,) * (x.ndim - 1))
    b = np.sum((2 * k - n - 1) * xs, axis=0) / (n * n)  # E|X-X'|/2 from the sorted members
    return a - b


def reliability(p, y, bins=REL_BINS) -> list[dict]:
    p, y = np.asarray(p, float), np.asarray(y, float)
    out = []
    for lo, hi in zip(bins[:-1], bins[1:], strict=True):
        sel = (p >= lo) & (p < hi)
        out.append({"bin": f"{lo:.1f}-{min(hi, 1):.1f}", "n": int(sel.sum()),
                    "forecast": float(p[sel].mean()) if sel.any() else float("nan"),
                    "observed": float(y[sel].mean()) if sel.any() else float("nan")})  # fmt: skip
    return out


def skill_interval(table: pd.DataFrame, col: str, ref: str) -> tuple[float, float, float]:
    """Brier skill of `col` against `ref` (1 - BS/BS_ref), with its 90% interval by day."""
    g = table.groupby("day")
    blocks = np.column_stack([g[col].sum(), g[ref].sum()])

    def stat(s):
        return 1 - s[0] / s[1] if s[1] else float("nan")

    point = stat(blocks.sum(axis=0))
    lo, hi = scores.interval(blocks, stat)
    return point, lo, hi


# --- Per pack ------------------------------------------------------------------------------------


def climatology(conn, pack, cells: list[str]) -> dict[str, float]:
    a, b = CLIM
    if pack.country != "IND":
        a = date(2011, 1, 1)  # Nepal: ERA5 held from 2011
    obs = ens.read_obs(conn, pack, cells, a, b)
    obs = obs[pd.to_datetime(obs["day"]).dt.month.isin([6, 7, 8, 9])]
    return {k: float((obs["rain_mm"] >= t).mean()) for k, t in ens.THRESHOLDS.items()}


def event_cells(conn, pack: str, hazard: str, cells: list[str]) -> pd.DataFrame:
    ev = data.event_cells(conn, pack)
    ev = ev[ev["kind"].isin(KINDS[hazard])]
    inside = conn.execute(
        text("SELECT cell_id FROM cells WHERE res = 8 AND query_cell = ANY(:q)"), {"q": cells}
    ).fetchall()
    inside = {c for (c,) in inside}
    ev = ev[ev["cell_id"].isin(inside)]
    keep = ev["day"].map(lambda d: any(a <= d <= b for a, b in SEASONS))
    return ev[keep]


def model_context(pack_name: str, res8: pd.DataFrame, cells: list[str], boot: dict | None):
    from models import flood_v2, landslide_v2

    qidx = {c: j for j, c in enumerate(cells)}
    res8 = res8[res8["query_cell"].isin(qidx)].reset_index(drop=True)
    ctx = {"res8": res8, "cell_q": res8["query_cell"].map(qidx).to_numpy()}
    if HAZARD.get(pack_name) == "flood":
        m = flood_v2.load()
        hs = m["hand_steps"]
        ctx.update(hazard="flood", model=m,
                   steps=np.asarray(flood_v2.steps(res8["hand_p10_m"], hs["h0"], hs["h1"]), float),
                   boot=ens.paired(boot["flood_v2"], m) if boot else None)  # fmt: skip
    else:
        m = landslide_v2.load()
        fold = m["folds"][pack_name]
        norm = landslide_v2.normals_frame(m, pack_name).reindex(cells)
        refits = ens.paired(boot["landslide_v2"][pack_name], fold) if boot else None
        ctx.update(hazard="landslide", fold=fold, p99_3=norm["p99_3"].to_numpy(float),
                   mean_15=norm["mean_15"].to_numpy(float),
                   steps=np.asarray(ens.landslide_step(res8["slope_mean_deg"]), float),
                   boot=refits)  # fmt: skip
    return ctx


def level_chance(path, lead, ctx, boot=False) -> np.ndarray:
    """(res-8 cells,) chance of orange or worse over the members of `path`."""
    b = ens.bands_by_member(path, lead, ctx["hazard"], ctx, ctx["boot"] if boot else None)
    return ens.chance(ens.levels(b, ctx["steps"], ctx["cell_q"]), ens.ORANGE)


def score_pack(conn, pack_name: str, fitted: dict, boot: dict | None) -> dict:
    from models import flood_v2

    pack = regions.load(pack_name)
    cells = fitted["packs"][pack_name]["cells"]
    lead_n = len(ens.LEADS)
    rain_rows, level_rows, season_rows = [], [], []
    clim = climatology(conn, pack, cells)
    hazard = HAZARD.get(pack_name, "landslide")
    ctx = model_context(pack_name, ens.read_res8(conn, pack_name), cells, boot)
    ev = event_cells(conn, pack_name, hazard, cells)
    ev_days = {d: set(g["cell_id"]) for d, g in ev.groupby("day")}
    pos = {c: i for i, c in enumerate(ctx["res8"]["cell_id"])}
    for a, b in SEASONS:
        fc = ens.forecast_days(ens.read_forecast(conn, cells, a - timedelta(days=3), b))
        obs = ens.read_obs(conn, pack, cells, a - timedelta(days=20), b + timedelta(days=4))
        ow = obs.pivot_table(index="day", columns="query_cell", values="rain_mm")
        ow = ow.reindex(columns=cells)
        tides = None
        if hazard == "flood":
            tides = flood_v2.tide_highs(pd.date_range(a - timedelta(days=3), b).date)
        for run_day, g in fc.groupby("run_day"):
            f = np.full((len(cells), lead_n), np.nan)
            for r in g.itertuples():
                f[cells.index(r.query_cell), r.lead - 1] = r.f
            back_days = [run_day - timedelta(days=k) for k in range(ens.BACK_DAYS, -1, -1)]
            fut_days = [run_day + timedelta(days=lead) for lead in ens.LEADS]
            back = ow.reindex(back_days).to_numpy(float).T
            y = ow.reindex(fut_days).to_numpy(float).T  # (cells, leads)
            scen = ens.run_scenarios(fitted, pack_name, cells, f, run_day)
            for j, c in enumerate(cells):
                for li, lead in enumerate(ens.LEADS):
                    if np.isnan(f[j, li]) or np.isnan(y[j, li]):
                        continue
                    row = {"pack": pack_name, "day": fut_days[li], "lead": lead, "cell": c,
                           "f": f[j, li], "y": y[j, li],
                           "crps_ens": float(crps_members(scen[:, j, li], np.asarray(y[j, li]))),
                           "crps_det": abs(f[j, li] - y[j, li])}  # fmt: skip
                    for k, t in ens.THRESHOLDS.items():
                        row[f"obs_{k}"] = float(y[j, li] >= t)
                        row[f"det_{k}"] = float(f[j, li] >= t)
                        row[f"ens_{k}"] = float((scen[:, j, li] >= t).mean())
                        row[f"clim_{k}"] = clim[k]
                    rain_rows.append(row)
            if np.isnan(back[:, -3:]).any():
                continue
            futures = {"det": f[None], "scen": scen, "perfect": y[None]}
            for li, lead in enumerate(ens.LEADS):
                day = run_day + timedelta(days=lead - 1)  # the event day D (rain: IMD day D+1)
                if not a <= day <= b or np.isnan(f[:, li]).all():
                    continue
                if hazard == "flood":
                    ctx["tide_m"] = float(tides.loc[pd.Timestamp(day)])
                ch = {k: level_chance(ens.paths(back, v), lead, ctx) for k, v in futures.items()}
                if ctx["boot"]:
                    ch["scen_boot"] = level_chance(ens.paths(back, scen), lead, ctx, boot=True)
                season_rows.append({"pack": pack_name, "day": day, "lead": lead,
                                    **{f"any_{k}": float(np.nanmax(v)) if np.isfinite(v).any()
                                       else np.nan for k, v in ch.items()}})  # fmt: skip
                if day in ev_days:
                    idx = [pos[c] for c in ev_days[day] if c in pos]
                    top = {k: float(np.nanmax(v[idx])) for k, v in ch.items()}
                    level_rows.append(
                        {"pack": pack_name, "day": day, "lead": lead, "cells": len(idx), **top}
                    )
    return {
        "rain": pd.DataFrame(rain_rows),
        "levels": pd.DataFrame(level_rows),
        "season": pd.DataFrame(season_rows),
        "clim": clim,
        "cells": cells,
        "hazard": hazard,
    }


# --- Card ----------------------------------------------------------------------------------------


def _f(x, nd=3) -> str:
    return "—" if x is None or (isinstance(x, float) and np.isnan(x)) else f"{x:.{nd}f}"


def rain_tables(rain: pd.DataFrame) -> list[str]:
    lines = ["| Packs | Threshold | Lead | Cell-days | Observed | Brier single run | "
             "Brier scenarios | Brier climatology | Skill single run | Skill scenarios (90%) |",
             "|---|---|---|---|---|---|---|---|---|---|"]  # fmt: skip
    groups = [("Mumbai", rain[rain["pack"] == "mumbai"]),
              ("Hill packs", rain[rain["pack"] != "mumbai"])]  # fmt: skip
    for name, g0 in groups:
        for k, t in ens.THRESHOLDS.items():
            for lead in ens.LEADS:
                g = g0[g0["lead"] == lead].copy()
                if g.empty:
                    continue
                for m in ("det", "ens", "clim"):
                    g[f"se_{m}"] = (g[f"{m}_{k}"] - g[f"obs_{k}"]) ** 2
                s_det = skill_interval(g, "se_det", "se_clim")[0]
                s, lo, hi = skill_interval(g, "se_ens", "se_clim")
                lines.append(
                    f"| {name} | {t:g} mm | {lead} | {len(g)} | {int(g[f'obs_{k}'].sum())} | "
                    f"{_f(g['se_det'].mean(), 4)} | {_f(g['se_ens'].mean(), 4)} | "
                    f"{_f(g['se_clim'].mean(), 4)} | {_f(s_det, 2)} | "
                    f"{_f(s, 2)} ({_f(lo, 2)} to {_f(hi, 2)}) |"
                )
    return lines


def crps_table(rain: pd.DataFrame) -> list[str]:
    lines = ["| Pack | Lead | Cell-days | Mean rain observed (mm) | Mean forecast (mm) | "
             "Error of the single run (mm) | CRPS of the scenarios (mm) |",
             "|---|---|---|---|---|---|---|"]  # fmt: skip
    for (pack, lead), g in rain.groupby(["pack", "lead"]):
        lines.append(f"| {pack} | {lead} | {len(g)} | {g['y'].mean():.1f} | {g['f'].mean():.1f} | "
                     f"{g['crps_det'].mean():.1f} | {g['crps_ens'].mean():.1f} |")  # fmt: skip
    return lines


def reliability_table(rain: pd.DataFrame) -> list[str]:
    lines = ["| Threshold | Chance given | Cell-days | Mean chance | Observed share |",
             "|---|---|---|---|---|"]  # fmt: skip
    for k, t in ens.THRESHOLDS.items():
        for r in reliability(rain[f"ens_{k}"], rain[f"obs_{k}"]):
            lines.append(f"| {t:g} mm | {r['bin']} | {r['n']} | {_f(r['forecast'], 2)} | "
                         f"{_f(r['observed'], 2)} |")  # fmt: skip
    return lines


def level_table(levels: pd.DataFrame, season: pd.DataFrame) -> list[str]:
    cols = [("perfect", "observed rain"), ("det", "single run"), ("scen", "scenarios"),
            ("scen_boot", "scenarios + refits")]  # fmt: skip
    have = [c for c in cols if c[0] in levels.columns or f"any_{c[0]}" in season.columns]
    lines = ["| Pack | Lead | Event days | " + " | ".join(
        f"Orange from {n}" if k in ("perfect", "det") else f"Mean chance, {n} (days >= 50%)"
        for k, n in have) + " | Season days with any orange: single run / chance >= 50% |",
        "|---|---|---|" + "---|" * len(have) + "---|"]  # fmt: skip
    for (pack, lead), g in season.groupby(["pack", "lead"]):
        e = levels[(levels["pack"] == pack) & (levels["lead"] == lead)] if len(levels) else levels
        cells = []
        for k, _ in have:
            if e.empty or k not in e:
                cells.append("—")
            elif k in ("perfect", "det"):
                cells.append(f"{int((e[k] >= 1).sum())} of {len(e)}")
            else:
                cells.append(f"{e[k].mean():.2f} ({int((e[k] >= 0.5).sum())})")
        det = (g["any_det"] >= 1).mean()
        sc = (g["any_scen"] >= 0.5).mean()
        lines.append(f"| {pack} | {lead} | {len(e)} | " + " | ".join(cells)
                     + f" | {det:.0%} / {sc:.0%} of {len(g)} |")  # fmt: skip
    return lines


def write_card(out: dict, fitted: dict, boot: dict | None):
    rain = pd.concat([o["rain"] for o in out.values()], ignore_index=True)
    levels = pd.concat([o["levels"] for o in out.values()], ignore_index=True)
    season = pd.concat([o["season"] for o in out.values()], ignore_index=True)
    fit_lines = []
    for name, m in fitted["packs"].items():
        if "error" in m:
            fit_lines.append(f"| {name} | — | — | — | {m['error']} |")
            continue
        bins = ", ".join(f"lead {k}: {len(v['edges']) - 1}" for k, v in m["errors"].items())
        pairs = sum(v["pairs"] for v in m["errors"].values())
        fit_lines.append(f"| {name} | {len(m['cells'])} | {m['runs']} | {pairs} | {bins} "
                         f"({m['observed']}) |")  # fmt: skip
    clim = [f"| {p} | {_f(o['clim']['heavy'], 3)} | {_f(o['clim']['very_heavy'], 3)} |"
            for p, o in out.items()]  # fmt: skip
    n_boot = (f"{len(boot['flood_v2'])} flood v2 refits, landslide v2 "
              f"{min(len(v) for v in boot['landslide_v2'].values())}+ per pack"
              if boot else "not run (python -m models.ensemble --bootstrap)")  # fmt: skip
    lines = [
        "# Model card: ensemble uncertainty (Stage 33)",
        "",
        f"Written by `{COMMAND}` (also inside `python -m evaluation --card all`). "
        "Not fitted on the test set, not registered: TEST and decision support only.",
        "",
        "## What it is",
        "",
        "- **Live:** `python -m pipelines.sources.ensemble` stores every member of ECMWF IFS ENS "
        "(51) and NCEP GEFS (31) daily; `python -m models.ensemble --live --pack P` gives the "
        "chance of heavy rain per query cell and of orange or worse per res-8 cell. Open-Meteo "
        "keeps **no past ensemble runs**, so the live part cannot be scored until a monsoon has "
        "been collected (from 2026-12-08 on).",
        f"- **Past (scored here):** {ens.N_SCENARIOS} rain scenarios per ECMWF single run, from "
        "how wrong such runs were in the 2026 monsoon (error by forecast size and lead, with "
        "real days' error patterns kept across cells and leads). Model refits: "
        f"{n_boot}.",
        "",
        "## Scenario fit (June-September 2026, after the test set)",
        "",
        "| Pack | Query cells | Runs | Pairs | Bins (observed rain) |",
        "|---|---|---|---|---|",
        *fit_lines,
        "",
        "## Rain: heavy and very heavy days, 2024 and 2025 monsoons",
        "",
        "Skill is against each pack's 2000-2014 June-September frequency (1 = perfect, 0 = no "
        "better than climatology, below 0 = worse). The single run says 0 or 1; the scenarios "
        "give a share.",
        "",
        *rain_tables(rain),
        "",
        "Climatology used (share of June-September days at or above the threshold, sampled cells):",
        "",
        "| Pack | 64.5 mm | 115.6 mm |",
        "|---|---|---|",
        *clim,
        "",
        "### Reliability (all packs and leads)",
        "",
        "A reliable chance of 30% comes true on about 30% of the days it is given.",
        "",
        *reliability_table(rain),
        "",
        "### Rain amount",
        "",
        *crps_table(rain),
        "",
        "## Levels on labelled event days (sampled cells only)",
        "",
        "Event day D, lead L: the run of day D+1-L. `Orange from` counts event days at orange or "
        "worse on any event cell; `Mean chance` is the chance of orange or worse on the "
        "event's most-warned cell. The last column is the price: how often the pack's sampled "
        "cells would carry orange.",
        "",
        *level_table(levels, season),
        "",
        "## Known limits",
        "",
        "- Scenarios, not a real ensemble: they spread one run by its 2026 errors and cannot "
        "know when the weather itself is uncertain. The live ensemble can, once a season is "
        "collected.",
        "- One season of errors (2026) and the truth for it is IMD's real-time grid "
        "(preliminary, fewer gauges) in India and ERA5 in Nepal; 2024-2025 are scored against "
        "IMD's finished grid.",
        "- Sampled cells only (6 in Mumbai, 4 per hill pack: Open-Meteo counts every location "
        "as a call). Hill packs have few heavy-rain days at 0.25 degree, so their rows are thin.",
        "- Live members are raw, not corrected against IMD: ERA5-like models under-count "
        "Mumbai's extremes (Stage 29a).",
        "- Nepal reads ERA5 in 03 UTC days here, the harness in IST days.",
        "",
    ]
    path = card.CARDS / "ensemble_uncertainty.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def run(packs=None):
    fitted = ens.load_json(ens.SCENARIO_PATH, "--fit")
    boot = ens.load_json(ens.BOOTSTRAP_PATH, "--bootstrap") if ens.BOOTSTRAP_PATH.exists() else None
    names = [p for p in (packs or fitted["packs"]) if "error" not in fitted["packs"][p]]
    with data.live() as conn:
        out = {p: score_pack(conn, p, fitted, boot) for p in names}
    return write_card(out, fitted, boot)


def main(argv: list[str] | None = None) -> int:
    path = run(argv or None)
    print(f"wrote {path.relative_to(card.ROOT).as_posix()}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

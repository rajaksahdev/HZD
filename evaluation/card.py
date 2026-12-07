"""Model cards and the scoreboard, written from evaluate()'s numbers (never typed by hand)."""

import json
import math
from datetime import date
from pathlib import Path

import pandas as pd

from api.config import ROOT
from evaluation import run, testset
from replay import baseline

CARDS = ROOT / "docs" / "model_cards"
COMMAND = "python -m evaluation --card all --register"
TITLES = {
    "rule_imd": "Stage 29 rule, IMD rain",
    "rule_era5": "Stage 29 rule, ERA5 rain",
    "heavy_rain_imd": "Heavy-rain rule (64.5 mm), IMD",
    "slope_only": "Slope only (25 degrees)",
    "ward_flood_v1": "Mumbai flood model v1 (ward)",
    "ward_landslide_v1": "Mumbai landslide risk v1 (ward)",
}
BASELINE = {"flood": "heavy_rain_imd", "landslide": "slope_only"}
PACK_NAMES = {
    "mumbai": "Mumbai",
    "uttarakhand_alaknanda": "Uttarakhand",
    "himachal_kullu_mandi": "Kullu + Mandi",
    "sikkim": "Sikkim",
    "wayanad": "Wayanad",
    "nepal_bagmati": "Nepal Bagmati",
}
# Days people remember. Run on every method; dev-period days are shown but not scored.
FAMOUS = [
    ("mumbai", "2005-07-26", "flood", "944 mm at Santacruz"),
    ("mumbai", "2017-08-29", "flood", "city-wide flooding"),
    ("mumbai", "2021-07-18", "flood", "Chembur and Vikhroli (landslides outside the labels)"),
    ("mumbai", "2024-07-08", "flood", "city-wide waterlogging"),
    ("mumbai", "2025-08-19", "flood", "F-N and others flooded (the e2e drill)"),
    ("uttarakhand_alaknanda", "2013-06-16", "landslide", "Kedarnath"),
    ("uttarakhand_alaknanda", "2013-06-17", "flood", "Chorabari lake burst, Kedarnath"),
    ("himachal_kullu_mandi", "2023-07-09", "flood", "Beas floods, Mandi and Kullu"),
    ("wayanad", "2024-07-30", "landslide", "Mundakkai and Chooralmala"),
    ("sikkim", "2023-10-04", "flood", "South Lhonak lake burst, Teesta"),
    ("nepal_bagmati", "2021-06-15", "flood", "Melamchi flood, Helambu (Sindhupalchok)"),
    ("nepal_bagmati", "2024-09-28", "landslide", "106 landslides in one day; Jhyaple Khola"),
    ("nepal_bagmati", "2024-09-28", "flood", "Kathmandu valley floods (Nakkhu, Bagmati)"),
    ("nepal_bagmati", "2025-07-08", "flood", "Rasuwagadhi flood (lake burst in Tibet)"),
]


def _pct(v, digits: int = 0) -> str:
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "—"
    return f"{100 * v:.{digits}f}%"


def _num(v, digits: int = 2) -> str:
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "—"
    return f"{v:.{digits}f}"


def _range(pair) -> str:
    lo, hi = pair
    if any(isinstance(x, float) and math.isnan(x) for x in (lo, hi)):
        return ""
    return f" [{_pct(lo)}–{_pct(hi)}]"


def _level(v) -> str:
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "no data"
    return {0: "green", 1: "yellow", 2: "orange", 3: "red"}[int(v)]


def clean(out: dict) -> dict:
    """The scoreboard: evaluate()'s numbers without the internal lists, JSON-safe."""

    def fix(v):
        if isinstance(v, float) and math.isnan(v):
            return None
        if isinstance(v, float):
            return round(v, 4)
        if isinstance(v, dict):
            return {k: fix(x) for k, x in v.items() if not k.startswith("_") or k == "_lead"}
        if isinstance(v, list):
            return [fix(x) for x in v]
        if isinstance(v, date):
            return v.isoformat()
        return v

    return {
        "generated": date.today().isoformat(),
        "command": COMMAND,
        "testset": out["testset"],
        "pooled": fix(out["pooled"]),
        "packs": {
            p: {"cells": v["cells"], "people": round(v["people"]), "result": fix(v["result"])}
            for p, v in out["packs"].items()
        },
    }


def verdict(hazard: str, board: dict) -> list[str]:
    pooled = board["pooled"][hazard]
    base = BASELINE[hazard]
    r, e, b = pooled["rule_imd"], pooled["rule_era5"], pooled[base]

    def warn(method):
        rates = [
            p["result"][hazard][method]["season"]
            for p in board["packs"].values()
            if method in p["result"].get(hazard, {})
        ]
        days = sum(x["season_days"] for x in rates)
        return sum(x["warned_days"] for x in rates) / days if days else float("nan")

    def same_packs(method):
        """Hits and scored days of `method` in the packs that also have IMD (India): the only
        fair comparison with the IMD rule, since Nepal (30b) has ERA5 alone."""
        packs = [
            p["result"][hazard]
            for p in board["packs"].values()
            if "rule_imd" in p["result"].get(hazard, {}) and method in p["result"][hazard]
        ]
        hits = sum(x[method]["events"]["hits"] for x in packs)
        scored = sum(x[method]["events"]["scored"] for x in packs)
        return hits, scored, (hits / scored if scored else float("nan"))

    wr, wb = warn("rule_imd"), warn(base)
    eh, es, ep = same_packs("rule_era5")
    india = f"; in the packs with IMD, {eh} of {es} (POD {_pct(ep)})" if es != e["scored"] else ""
    lines = [
        f"- **With IMD rain** the rule puts the disaster's own cells at orange or red on "
        f"{r['hits']} of {r['scored']} test disaster days "
        f"(POD {_pct(r['pod'])}{_range(r['pod_90'])}), "
        f"and warns somewhere in the pack on {_pct(wr, 1)} of season days.",
        f"- **With ERA5 rain** (what the Stage 29 replays used) it catches {e['hits']} of "
        f"{e['scored']} (POD {_pct(e['pod'])}{_range(e['pod_90'])}){india}"
        + (
            ": the rain input, not the rule, loses most of the events IMD catches."
            if r["pod"] - ep >= 0.1
            else ": no better than IMD, so the rain input is not what is missing here."
        ),
        f"- **Baseline ({TITLES[base]})** catches {b['hits']} of {b['scored']} "
        f"(POD {_pct(b['pod'])}) and warns on {_pct(wb, 1)} of season days.",
    ]
    if r["pod"] >= b["pod"] and wr <= wb:
        word = "beats its baseline: as many catches or more, with fewer warning days."
    elif r["pod"] < b["pod"] and wr < wb:
        word = "does not beat its baseline: it warns on fewer days, but catches fewer disasters."
    else:
        word = "does not beat its baseline."
    lines.append(
        f"- **Verdict:** the IMD rule {word} It is the yardstick for Stages 31-32, not a "
        "warning system: look at the warned share beside each hit."
    )
    return lines


def rain_on_event_days(hazard: str, events: pd.DataFrame) -> list[str]:
    """The rule's own input on the labelled days (all years), against its yellow level."""
    edges = baseline.FLOOD_MM if hazard == "flood" else baseline.SLIDE_MM
    word = "day" if hazard == "flood" else "three-day"
    rows = events[(events["hazard"] == hazard) & (events["method"] == "rule_imd")]
    rows = rows[rows["score"].notna()]
    out = [
        f"| Pack | Labelled days with IMD | Median {word} rain | Highest | "
        f"Days at or over yellow ({edges[0]:g} mm) | Over orange ({edges[1]:g} mm) |",
        "|---|---|---|---|---|---|",
    ]
    for pack, g in rows.groupby("pack"):
        v = g["score"].astype(float)
        out.append(
            f"| {PACK_NAMES.get(pack, pack)} | {len(v)} | {v.median():.0f} mm | {v.max():.0f} mm | "
            f"{int((v >= edges[0]).sum())} | {int((v >= edges[1]).sum())} |"
        )
    return out


def score_table(hazard: str, board: dict) -> list[str]:
    head = (
        "| Pack | Method | Test days scored | Hits | POD [90%] | Warned share on hits | "
        "Season warn rate | Confirmed | PR-AUC (base rate) |"
    )
    out = [head, "|---|---|---|---|---|---|---|---|---|"]
    for pack, v in board["packs"].items():
        for method in run.METHODS[hazard]:
            r = v["result"].get(hazard, {}).get(method)
            if not r:
                continue
            ev, se, pr = r["events"], r["season"], r["pr_auc"]
            out.append(
                f"| {PACK_NAMES.get(pack, pack)} | {TITLES[method]} | {ev['scored']} of "
                f"{ev['event_days']} | {ev['hits']} | {_pct(ev['pod'])}{_range(ev['pod_90'])} | "
                f"{_pct(ev['hit_median_warned_share'])} | {_pct(se['warn_rate'], 1)} of "
                f"{se['season_days']} | {_pct(se['confirmed_share'])} | {_num(pr['pr_auc'], 3)} "
                f"({_num(pr['base_rate'], 3)}) |"
            )
    out.append("")
    out.append("| All packs | Method | Test days scored | Hits | POD [90%] |")
    out.append("|---|---|---|---|---|")
    for method in run.METHODS[hazard]:
        p = board["pooled"][hazard][method]
        out.append(
            f"| | {TITLES[method]} | {p['scored']} | {p['hits']} | "
            f"{_pct(p['pod'])}{_range(p['pod_90'])} |"
        )
    return out


def famous_table(hazard: str, events: pd.DataFrame) -> list[str]:
    methods = [m for m in run.METHODS[hazard]]
    out = [
        "| Pack | Day | What happened | Split | " + " | ".join(TITLES[m] for m in methods) + " |",
        "|---|---|---|---|" + "---|" * len(methods),
    ]
    for pack, day, hz, what in FAMOUS:
        if hz != hazard:
            continue
        d = date.fromisoformat(day)
        rows = events[(events["pack"] == pack) & (events["hazard"] == hz) & (events["day"] == d)]
        if rows.empty:
            out.append(
                f"| {PACK_NAMES[pack]} | {day} | {what} | — | "
                + " | ".join("not in the labels" for _ in methods)
                + " |"
            )
            continue
        cells = []
        for m in methods:
            r = rows[rows["method"] == m]
            if r.empty:
                cells.append("—")
                continue
            r = r.iloc[0]
            share = r["orange_share"]
            wide = "" if share is None or pd.isna(share) else f", {_pct(share)} of pack orange"
            cells.append(f"{_level(r['max_level'])}{wide}")
        split = rows.iloc[0]["split"]
        out.append(f"| {PACK_NAMES[pack]} | {day} | {what} | {split} | " + " | ".join(cells) + " |")
    return out


def lead_lines(hazard: str, board: dict) -> list[str]:
    out = [
        "| Pack | Event day | On the day | 1 day ahead | 2 days ahead |",
        "|---|---|---|---|---|",
    ]
    n = 0
    for pack, v in board["packs"].items():
        rows = pd.DataFrame(v["result"].get(hazard, {}).get("_lead", []))
        if rows.empty:
            continue
        for day, g in rows.groupby("event_day"):
            by = {
                int(r.lead_days): f"{r.level} ({int(r.pack_orange)} pack cells orange+)"
                for r in g.itertuples()
            }
            out.append(
                f"| {PACK_NAMES[pack]} | {day} | "
                + " | ".join(by.get(k, "—") for k in (0, 1, 2))
                + " |"
            )
            n += 1
    return out if n else ["No forecast replays in the test period for this hazard."]


def mumbai_cells(board: dict) -> list[str]:
    out = [
        "| Method | Cell-days flooded | Ruled-out cell-days | Hits | Misses | False alarms | "
        "POD | FAR | CSI [90%] |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for method in run.FLOOD_METHODS:
        r = (
            board["packs"]
            .get("mumbai", {})
            .get("result", {})
            .get("flood", {})
            .get(method, {})
            .get("cells")
        )
        if not r:
            continue
        out.append(
            f"| {TITLES[method]} | {r['hits'] + r['misses']} | "
            f"{r['false_alarms'] + r['correct_no']} | {r['hits']} | {r['misses']} | "
            f"{r['false_alarms']} | {_pct(r['pod'])} | {_pct(r['far'])} | "
            f"{_pct(r['csi'])}{_range(r['csi_90'])} |"
        )
    return out


def write_card(hazard: str, out: dict, board: dict, version: str) -> Path:
    ts = testset.load()
    events = run.events_frame(out)
    days = ts.test_event_days
    total = sum(v.get(hazard, 0) for v in days.values())
    no_data = {
        m: sum(
            p["result"][hazard][m]["events"]["no_data"]
            for p in board["packs"].values()
            if m in p["result"].get(hazard, {})
        )
        for m in run.METHODS[hazard]
    }
    outside = total - board["pooled"][hazard]["rule_imd"]["scored"] - no_data["rule_imd"]
    if hazard == "flood":
        what = (
            f"Flood level per res-8 cell and IST day from the day's rain: IMD classes heavy "
            f"{baseline.FLOOD_MM[0]} / very heavy {baseline.FLOOD_MM[1]} / extremely heavy "
            f"{baseline.FLOOD_MM[2]} mm give yellow / orange / red, kept where the cell's low "
            f"ground is within {baseline.LOW_LYING_M:.0f} m of the drainage (HAND), one level "
            f"lower up to {baseline.HIGH_M:.0f} m, none above."
        )
        kinds = "flood, flash flood and glacier lake flood"
    else:
        what = (
            f"Landslide level per res-8 cell and IST day from three-day rain: "
            f"{baseline.SLIDE_MM[0]:.0f} / {baseline.SLIDE_MM[1]:.0f} / "
            f"{baseline.SLIDE_MM[2]:.0f} mm "
            f"(Stage 15, fitted on 48 Maharashtra landslides) give yellow / orange / red on "
            f"slopes of {baseline.STEEP_DEG:.0f} degrees or more, one level lower from "
            f"{baseline.FLAT_DEG:.0f} degrees, none below."
        )
        kinds = "landslide"
    lines = [
        f"# Stage 29 rain rule ({hazard}): model card",
        "",
        f"Version: {version} · Date: {date.today().isoformat()} · Command: `{COMMAND}`",
        "",
        "Generated by `evaluation/card.py` from `docs/model_cards/scoreboard.json`. "
        "Do not edit by hand.",
        "",
        "## Verdict",
        "",
        *verdict(hazard, board),
        "",
        "## What it predicts",
        "",
        f"- {what}",
        "- Orange is where alerts start (Stage 13); a **hit** is orange or red on a cell the "
        "disaster touched, that day. The rule has no probability, so there is no reliability plot.",
        "- No training: the thresholds are fixed. That is why it is the yardstick later models "
        "must beat on the same test set.",
        "",
        "## Data",
        "",
        "- Five region packs (`regions/`): Mumbai, Uttarakhand (Chamoli + Rudraprayag), "
        "Kullu + Mandi, "
        "Sikkim, Wayanad; res-8 cells (about 0.7 km²) with HAND and slope (Stage 27b).",
        f"- Labels: `events` (Stage 28), {kinds} days. Most come from the NASA Global Landslide "
        "Catalog (to 2017) and hand-kept rows; Mumbai floods from `labels/flood_events.csv`.",
        "- **IMD** gridded daily rain (0.25°, gauges) at each res-5 query cell: the IMD day ends "
        "08:30 IST, so day D's rain is the IMD day D+1 and the three-day rain IMD D-1..D+1. These "
        "include hours after the morning of D: **observed rain as a perfect forecast, an upper "
        "bound, with no lead time.**",
        "- **ERA5** hourly reanalysis summed per IST day, only days with all 24 hours (held for "
        "Mumbai 2015-2025 all months, Uttarakhand June-September, the other packs' event windows).",
        "- Sources and licences: `docs/data_log.md`.",
        "",
        "## Split",
        "",
        f"- Frozen in `evaluation/testset.yaml` before any score was seen: dev {ts.dev[0]} to "
        f"{ts.dev[1]}, **test {ts.test[0]} to {ts.test[1]}**; season June-September.",
        f"- Fingerprint `{(ts.fingerprint or '')[:16]}…`; test {hazard} days per pack: "
        + ", ".join(f"{PACK_NAMES.get(p, p)} {v.get(hazard, 0)}" for p, v in days.items())
        + f" ({total} in all).",
        f"- {outside} of them touch no cell of their pack (catalogue points outside the wards or "
        "districts, or with no cell link) and cannot be scored on cells.",
        "- Region holdout (`holdout_folds`) is for trained models (Stages 31-32); this rule is "
        "not trained, so every pack is out of sample, except Mumbai landslides: the Stage 15 "
        "levels were fitted on Maharashtra landslides of 2007-2017, Mumbai's among them.",
        "",
        "## Scores (test period)",
        "",
        "POD: share of scored disaster days with orange+ on the disaster's cells. Warned share: "
        "median share of the pack at orange+ on the hit days (100% = the whole pack warned). "
        "Season warn rate: share of June-September days with any cell at orange+. Confirmed: share "
        "of warned days with a labelled event within a day (the rest are unconfirmed, not proven "
        "false: the catalogues miss most events). PR-AUC: how well the day's highest rain ranks "
        "event days among season days, base rate beside it. Intervals: 90%, whole days resampled.",
        "",
        *score_table(hazard, board),
        "",
        f"Days without the input: ERA5 {no_data['rule_era5']}, IMD {no_data['rule_imd']}.",
        "",
        "## Rain on the labelled days (IMD, dev and test)",
        "",
        "The rule's own input at the disaster's query cells (highest over them), against its "
        "levels. Where the median sits far under yellow, no rain threshold of this kind can "
        "catch the events, whatever the terrain step does.",
        "",
        *rain_on_event_days(hazard, events),
        "",
    ]
    if hazard == "flood":
        lines += [
            "## Mumbai cell-days",
            "",
            "Mumbai is the only pack with ruled-out days (dry days from "
            "`labels/flood_events.csv`). "
            "They are dry, so any rain-based method gets them right: FAR here says little. The "
            "season warn rate above is the better false-alarm guide.",
            "",
            *mumbai_cells(board),
            "",
        ]
    lines += [
        "## Lead time (stored Stage 29 forecast replays, ECMWF IFS)",
        "",
        "Level on the disaster's cells when issued 0, 1 and 2 days ahead (00:00 IST, forecast run "
        "at least 6 h old). Only 2024-2025 have archived forecasts.",
        "",
        *lead_lines(hazard, board),
        "",
        "## Famous events",
        "",
        "Highest level on the disaster's cells, and the share of the pack at orange+ that day.",
        "",
        *famous_table(hazard, events),
        "",
        "## Known limits",
        "",
        "- Labels are few and unreviewed, and come almost only from catalogues that end in 2017; "
        "a missed event costs a hit, an unreported one looks like an unconfirmed warning.",
        "- IMD is a gauge grid at 25 km, used here as if known in advance: real forecasts do "
        "worse (lead-time table). ERA5 smooths extremes (Mumbai 2 Jul 2019: about 38 mm against "
        "gauges near 375 mm).",
        "- Rain is per query cell (about 250 km²): every res-8 cell in it gets the same rain, so "
        "a hit often comes with a wide warning.",
        "- Glacier lake bursts (Sikkim 2023, Kedarnath 2013) have little or no rain signal; "
        "Stage 32's upstream countdown is meant for them.",
        "- The Mumbai ward models are scored in sample (see their notes) and only in Mumbai.",
        "",
        "## Reproduce",
        "",
        "```bash",
        "docker compose up -d db                     # the live and replay databases",
        COMMAND,
        "```",
        "",
        "Bootstrap: 500 resamples of whole days, seed 0. Registered in MLflow as `baseline_rule` "
        f"({version}) with both cards; `python -m models.registry --list` shows it.",
        "",
    ]
    path = CARDS / f"baseline_rule_{hazard}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def write_index(board: dict, registered: dict) -> Path:
    """docs/model_cards/README.md: every registered model, its report and its card."""
    from models import registry

    reports = {
        "flood": "../flood_model.md",
        "tide": "../flood_model.md",
        "rain_correction": "../forecast_skill.md",
        "heat": "../heat.md",
        "landslide": "../landslide.md",
        "landslide_trigger": "../landslide_risk.md",
        "blend": "../blend.md",
        "baseline_rule": "baseline_rule_flood.md",
    }
    lines = [
        "# Model cards",
        "",
        "Generated by `python -m evaluation --card all`. The frozen test set is "
        "`evaluation/testset.yaml`; every number later models must beat is in `scoreboard.json`.",
        "",
        "| Model | What it is | Registered | Card or report |",
        "|---|---|---|---|",
    ]
    for name, (_files, what, _cmd) in registry.MODELS.items():
        version = registered.get(name)
        v = f"v{version['version']}" if version else "not registered"
        if name == "baseline_rule":
            link = "[flood](baseline_rule_flood.md), [landslide](baseline_rule_landslide.md)"
        else:
            report = reports.get(name, "../README.md")
            link = f"[report]({report}) (generated in its stage; no full card yet)"
        lines.append(f"| `{name}` | {what} | {v} | {link} |")
    lines += [
        "",
        "Mumbai's flood model v1 and landslide risk v1 are also scored, in sample, inside the "
        "rule's cards, so all methods sit on one test set.",
        "",
    ]
    path = CARDS / "README.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def write_scoreboard(board: dict) -> Path:
    path = CARDS / "scoreboard.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(board, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return path

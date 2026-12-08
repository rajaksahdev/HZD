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
    "flood_v2": "Mumbai flood model v2 (cell)",
    "local_p99": "Own 99th percentile (3-day rain)",
    "landslide_v2": "Landslide model v2 (held-out pack)",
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


V2_COMMAND = "python -m models.flood_v2 --train && python -m evaluation --card all --register"
V2_COMPARE = ("rule_imd", "heavy_rain_imd", "ward_flood_v1", "flood_v2")


def v2_targets(board: dict) -> dict:
    """The Stage 30 targets for Stage 31, from Mumbai's test rows: catch as many flood days as
    the IMD rule, with a smaller warned share than the rule and far fewer warning days than
    flood v1 (half or less)."""
    r = board["packs"]["mumbai"]["result"]["flood"]
    v2, rule, v1 = r["flood_v2"], r["rule_imd"], r["ward_flood_v1"]
    return {
        "catches": v2["events"]["hits"] >= rule["events"]["hits"],
        "share": (v2["events"]["hit_median_warned_share"] or 1)
        < (rule["events"]["hit_median_warned_share"] or 0),
        "warn_days": v2["season"]["warn_rate"] <= 0.5 * v1["season"]["warn_rate"],
        "fewer_days_than_rule": v2["season"]["warn_rate"] <= rule["season"]["warn_rate"],
    }


def write_v2_card(out: dict, board: dict, version: str) -> Path:
    """docs/model_cards/flood_v2.md: Mumbai flood model v2 against the Stage 30 yardsticks."""
    from models import flood_v2 as v2

    model = v2.load()
    tr, hs, lv = model["training"], model["hand_steps"], model["levels"]
    ts = testset.load()
    r = board["packs"]["mumbai"]["result"]["flood"]
    me, rule, v1 = r["flood_v2"], r["rule_imd"], r["ward_flood_v1"]
    ok = v2_targets(board)
    events = run.events_frame(out)
    ev = events[(events["pack"] == "mumbai") & (events["hazard"] == "flood")]
    ev = ev[ev["split"] == "test"]

    def yes(flag):
        return "met" if flag else "**not met**"

    rows = [
        "| Method | Test flood days caught | POD [90%] | Warned share on hits | Season warn rate "
        "| Confirmed | PR-AUC (base rate) |",
        "|---|---|---|---|---|---|---|",
    ]
    for m in V2_COMPARE:
        x = r[m]
        e, s, p = x["events"], x["season"], x["pr_auc"]
        rows.append(
            f"| {TITLES[m]} | {e['hits']} of {e['scored']} | {_pct(e['pod'])}"
            f"{_range(e['pod_90'])} | {_pct(e['hit_median_warned_share'])} | "
            f"{_pct(s['warn_rate'], 1)} of {s['season_days']} | {_pct(s['confirmed_share'])} | "
            f"{_num(p['pr_auc'], 3)} ({_num(p['base_rate'], 3)}) |"
        )
    days = [
        "| Day | " + " | ".join(TITLES[m] for m in V2_COMPARE) + " |",
        "|---|" + "---|" * len(V2_COMPARE),
    ]
    for d in sorted(ev["day"].unique()):
        cells = []
        for m in V2_COMPARE:
            x = ev[(ev["day"] == d) & (ev["method"] == m)]
            if x.empty:
                cells.append("—")
                continue
            x = x.iloc[0]
            share = x["orange_share"]
            wide = "" if share is None or pd.isna(share) else f", {_pct(share)} orange"
            cells.append(f"{_level(x['max_level'])}{wide}")
        days.append(f"| {d} | " + " | ".join(cells) + " |")
    coef = ", ".join(f"{f} {model['coef'][f]:.2f}" for f in v2.FEATURES)
    left = ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in sorted(tr["left_out"].items()))
    oy_pod, oy_warn = tr["out_of_year_pod"], tr["out_of_year_warn_rate"]
    if all(ok[k] for k in ("catches", "share", "warn_days")):
        word = "meets the three Stage 30 targets"
    else:
        word = "does not meet every Stage 30 target"
    rule_days = (
        "and on fewer season days than the IMD rule"
        if ok["fewer_days_than_rule"]
        else f"but on more season days than the IMD rule ({_pct(rule['season']['warn_rate'], 1)})"
    )
    lines = [
        "# Mumbai flood model v2: model card",
        "",
        f"Version: {version} · Date: {date.today().isoformat()} · Command: `{V2_COMMAND}`",
        "",
        "Generated by `evaluation/card.py` from the model file and `scoreboard.json`. "
        "Do not edit by hand. Registered as a **candidate**: the live engine still runs flood v1 "
        "until a promotion with operator password and TOTP (Stage 20).",
        "",
        "## Verdict",
        "",
        f"- Catches {me['events']['hits']} of {me['events']['scored']} Mumbai test flood days; "
        f"the IMD rule {rule['events']['hits']}, flood v1 {v1['events']['hits']}: "
        f"{yes(ok['catches'])}.",
        f"- Warned share on the days it catches: {_pct(me['events']['hit_median_warned_share'])}"
        f" against the rule's {_pct(rule['events']['hit_median_warned_share'])}: "
        f"{yes(ok['share'])}. All of the difference comes from the HAND cut (below), which the "
        "ward-level labels cannot check.",
        f"- Warns on {_pct(me['season']['warn_rate'], 1)} of season days against flood v1's "
        f"{_pct(v1['season']['warn_rate'], 1)} (target: half or less): {yes(ok['warn_days'])}, "
        f"{rule_days}.",
        *(
            [
                f"- The price of the HAND cut: of the flooded cell-days (every cell of a flooded "
                f"ward), v2 marks {_pct(me['cells']['pod'])} at orange or red, the rule "
                f"{_pct(rule['cells']['pod'])}."
            ]
            if me.get("cells") and rule.get("cells")
            else []
        ),
        f"- **Verdict:** v2 {word} on {me['events']['scored']} test days. That is too few to "
        "rank it firmly against the rule (see the intervals); it ranks flood days better "
        f"(PR-AUC {_num(me['pr_auc']['pr_auc'], 2)} against "
        f"{_num(rule['pr_auc']['pr_auc'], 2)}).",
        "",
        "## What it predicts",
        "",
        "- **Day part:** the chance that flooding is reported in Mumbai, per query cell and IST "
        "day, from a logistic regression with coefficients kept at zero or above on log(1 + IMD "
        "rain of the day), log(1 + IMD rain of the two days before) and the day's highest "
        f"astronomical tide. Coefficients (standardised inputs): {coef}.",
        f"- **Levels:** yellow from {lv['yellow']:.3f}, orange from {lv['orange']:.3f}, red "
        f"from {lv['red']:.3f}: the highest probabilities that still catch 95%, 80% and 40% of "
        "the dev flood days out of year.",
        f"- **Cell part:** cells whose HAND p10 is at most {hs['h0']:g} m keep the level, "
        + (
            f"up to {hs['h1']:g} m one level lower, higher cells are never warned. "
            if hs["h1"] > hs["h0"]
            else "higher cells are never warned. "
        )
        + "Chosen as the tightest "
        "steps that catch the dev ward-level flood events as often as the rule's 5 m / 20 m "
        f"({_pct(hs['dev_hit'])} of {tr['ward_events_dev']} place reports; warned share "
        f"{_pct(hs['dev_share'])} against {_pct(hs['rule_steps_dev_share'])}).",
        "- Like the rule, IMD rain of the whole day is used as if known that morning: an upper "
        "bound, no lead time.",
        "",
        "## Data and labels",
        "",
        f"- June-September {tr['period'][0][:4]}-{tr['period'][1][:4]}, {tr['days']} days, "
        f"{tr['flood_days']} with a reported flood: `labels/flood_events.csv` and "
        "`labels/mumbai_flood_search.csv` (news searched in Stage 31 around most very heavy rain "
        f"days of 2000-2014; dates from search summaries, unreviewed). Left out: {left}.",
        "- A day without a report is taken as no flood. Many floods are never reported, so the "
        "probability is the chance of a **reported** flood.",
        "- 2000-2004 are left out: too little news from those years is online to say a day had "
        "no flooding.",
        f"- Out of year on the dev days: orange catches {_pct(oy_pod['orange'])} of flood days and "
        f"is reached on {_pct(oy_warn['orange'], 1)} of days; red {_pct(oy_pod['red'])} on "
        f"{_pct(oy_warn['red'], 1)}.",
        "",
        "## Split",
        "",
        f"- Fitted only on days before the frozen test set ({ts.test[0]} to {ts.test[1]}), "
        f"fingerprint `{(ts.fingerprint or '')[:16]}…`: its last training day is "
        f"{v2.DEV_END} (checked against the test set by `tests/test_flood_v2.py`), and the model "
        "code never imports the harness. The Stage 31 labels are all before 2015, so the test "
        "set did not change; the fingerprint is stored with the registered version.",
        "",
        "## Scores on Mumbai's test days",
        "",
        *rows,
        "",
        *days,
        "",
        "Cell-days and the other packs: `baseline_rule_flood.md` (v2 runs in Mumbai only).",
        "",
        "## Known limits",
        "",
        f"- {me['events']['scored']} test flood days: one more or one fewer catch moves POD by "
        f"{_pct(1 / max(me['events']['scored'], 1))}.",
        "- Labels are dated from news summaries; many were not opened and none were reviewed. "
        "Flood days that nobody reported count as no flood.",
        "- Mumbai's labels name wards, not streets, so whether the low cells inside a ward were "
        "the ones that flooded is not tested: the HAND cut is an assumption the labels allow, "
        "not one they prove.",
        "- Rain is the IMD grid (25 km) at six query cells; the tide is astronomical (no surge).",
        "- No replay wiring yet: `models.flood_v2.cell_levels` is ready for it.",
        "",
    ]
    path = CARDS / "flood_v2.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


LS_COMMAND = "python -m models.landslide_v2 --train && python -m evaluation --card all --register"
LS_COMPARE = ("rule_imd", "rule_era5", "slope_only", "local_p99", "landslide_v2")
HILL_PACKS = ("uttarakhand_alaknanda", "himachal_kullu_mandi", "sikkim", "wayanad", "nepal_bagmati")


def ls_targets(board: dict) -> dict:
    """Stage 32a's targets, over the hill packs: catch more test landslide days than the rule
    (IMD in India, ERA5 in Nepal), on at most half the season days slope-only warns, and rank
    landslide days better than the rule (PR-AUC) in most hill packs."""
    hits = {"v2": 0, "rule": 0}
    warn, better = [], 0
    packs = 0
    for pack in HILL_PACKS:
        r = board["packs"].get(pack, {}).get("result", {}).get("landslide", {})
        if "landslide_v2" not in r:
            continue
        rule = r.get("rule_imd") or r.get("rule_era5")
        packs += 1
        hits["v2"] += r["landslide_v2"]["events"]["hits"]
        hits["rule"] += rule["events"]["hits"]
        warn.append(r["landslide_v2"]["season"]["warn_rate"])
        a, b = r["landslide_v2"]["pr_auc"]["pr_auc"], rule["pr_auc"]["pr_auc"]
        better += int(a is not None and b is not None and a > b)
    return {
        "catches": hits["v2"] > hits["rule"],
        "warn_days": bool(warn) and max(warn) <= 0.5,
        "ranking": packs > 0 and better > packs / 2,
        "hits": hits,
        "better_ranked": better,
        "packs": packs,
    }


def write_landslide_v2_card(out: dict, board: dict, version: str) -> Path:
    """docs/model_cards/landslide_v2.md: landslide model v2, each pack scored out of region."""
    from models import landslide_v2 as lv2

    model = lv2.load()
    final, tr = model["final"], model["training"]
    ok = ls_targets(board)

    def yes(flag):
        return "met" if flag else "**not met**"

    rows = [
        "| Pack | Method | Test days scored | Hits | POD [90%] | Warned share on hits | "
        "Season warn rate | Confirmed | PR-AUC (base rate) |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for pack in HILL_PACKS:
        res = board["packs"].get(pack, {}).get("result", {}).get("landslide", {})
        for m in LS_COMPARE:
            r = res.get(m)
            if not r or not r["events"]["event_days"]:
                continue
            e, se, pr = r["events"], r["season"], r["pr_auc"]
            rows.append(
                f"| {PACK_NAMES.get(pack, pack)} | {TITLES[m]} | {e['scored']} of "
                f"{e['event_days']} | {e['hits']} | {_pct(e['pod'])}{_range(e['pod_90'])} | "
                f"{_pct(e['hit_median_warned_share'])} | {_pct(se['warn_rate'], 1)} | "
                f"{_pct(se['confirmed_share'])} | {_num(pr['pr_auc'], 3)} "
                f"({_num(pr['base_rate'], 3)}) |"
            )
    pooled = ["| All packs | Test days scored | Hits | POD [90%] |", "|---|---|---|---|"]
    for m in LS_COMPARE:
        p = board["pooled"]["landslide"].get(m)
        if p:
            pooled.append(
                f"| {TITLES[m]} | {p['scored']} | {p['hits']} | {_pct(p['pod'])}"
                f"{_range(p['pod_90'])} |"
            )
    folds = ["| Left-out pack | Fitted on | Landslide cell-days | Orange reached on (dev) |",
             "|---|---|---|---|"]  # fmt: skip
    for pack, f in model["folds"].items():
        folds.append(
            f"| {PACK_NAMES.get(pack, pack)} | {len(f['packs'])} packs | {f['positives']} | "
            f"{_pct(f['out_of_pack']['orange']['cell_day_rate'])} of cell-days |"
        )
    oop = final["out_of_pack"]
    met = all(ok[k] for k in ("catches", "warn_days", "ranking"))
    lines = [
        "# Landslide model v2 (hill packs): model card",
        "",
        f"Version: {version} · Date: {date.today().isoformat()} · Command: `{LS_COMMAND}`",
        "",
        "Generated by `evaluation/card.py` from the model file and `scoreboard.json`. "
        "Do not edit by hand. Registered as a **candidate**; nothing live uses it.",
        "",
        "## Verdict",
        "",
        f"- Catches {ok['hits']['v2']} hill-pack test landslide days against the Stage 29 "
        f"rule's {ok['hits']['rule']}: {yes(ok['catches'])}.",
        "- Warns on at most half the season days slope-only warns (every day): "
        f"{yes(ok['warn_days'])}.",
        f"- Ranks landslide days better than the rule (PR-AUC) in {ok['better_ranked']} of "
        f"{ok['packs']} hill packs: {yes(ok['ranking'])}.",
        "- **Verdict:** "
        + (
            "v2 meets the Stage 32a targets."
            if met
            else "v2 does not meet the Stage 32a targets. Its orange level was set to catch 80% "
            "of training landslide cell-days, and on the dev years (out of pack) that already "
            f"meant orange on {_pct(oop['orange']['cell_day_rate'])} of query cell-days: rain "
            "against the cell's own normal separates catalogued landslide days only weakly "
            f"(red: {_pct(oop['red']['pod'])} of them on {_pct(oop['red']['cell_day_rate'])} "
            "of cell-days). It ends up close to slope-only. The levels were kept as planned, "
            "not retuned after the test scores."
        ),
        "",
        "## What it predicts",
        "",
        "- The chance of a catalogued landslide per query cell (about 250 km2) and IST day, "
        "from log(1 + three-day rain / the cell's 99th percentile) and log(1 + fifteen-day "
        "rain / the cell's mean), normals from June-September 2000-2014 of the same rain "
        "source; logistic regression with coefficients kept at zero or above "
        f"(final model: {final['coef'][0]:.2f}, {final['coef'][1]:.2f} on standardised inputs).",
        "- Level per res-8 cell: the band cut from the chance, minus the Stage 29 slope step. "
        "The GSI susceptibility zonation that should replace the slope step is blocked "
        "(NEEDS_FROM_ME item 3).",
        "- Rain: IMD in India (as the harness, observed rain as a perfect forecast), ERA5 in "
        "Nepal (normals from 2011-2014, all that is held before the test set).",
        "",
        "## Region holdout",
        "",
        "Each pack is scored by the model fitted on the other packs only "
        "(`evaluation/testset.yaml`, `holdout_folds`). Levels come from out-of-pack "
        "probabilities inside the training packs.",
        "",
        *folds,
        "",
        "## Labels",
        "",
        f"- Landslide events (Stage 28) per query cell and day, June-September "
        f"{tr['labels'][0][:4]}-{tr['labels'][1][:4]}; cell-days next to a landslide day left "
        "out. Per pack (landslide cell-days / cell-days): "
        + ", ".join(
            f"{PACK_NAMES.get(r, r)} {v['landslide_cell_days']} / {v['cell_days']:,}"
            for r, v in tr["per_pack"].items()
        )
        + ".",
        "- A cell-day without a catalogued landslide counts as none; the catalogues miss most.",
        "",
        "## Scores (test period, hill packs)",
        "",
        *rows,
        "",
        *pooled,
        "",
        "Mumbai's single test landslide day is in `baseline_rule_landslide.md`.",
        "",
        "## Known limits",
        "",
        "- Rain at 25 km (IMD) or 0.25 degree (ERA5) per query cell of about 250 km2: a "
        "landslide is a slope, the rain that triggered it is often a local burst neither sees.",
        "- Labels are catalogues (NASA GLC to 2017, BIPAD in Nepal, hand-kept rows) with "
        "coarse places and dates; Nepal has most of them.",
        "- The slope step is the Stage 29 one; susceptibility maps (GSI) are blocked.",
        "- ERA5 under-counts extreme rain (Stage 30); IMERG for Nepal is blocked (item 14).",
        "",
    ]
    path = CARDS / "landslide_v2.md"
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
        elif name == "flood_v2":
            link = "[card](flood_v2.md)"
        elif name == "landslide_v2":
            link = "[card](landslide_v2.md)"
        else:
            report = reports.get(name, "../README.md")
            link = f"[report]({report}) (generated in its stage; no full card yet)"
        lines.append(f"| `{name}` | {what} | {v} | {link} |")
    lines.append(
        "| `upstream_countdown` | Upstream countdown: arrival times below a burst lake or "
        "river point (Stage 32b) | not fitted, not registered | [card](upstream_countdown.md) |"
    )
    lines.append(
        "| `ensemble_uncertainty` | Rain scenarios from 2026 errors and live ECMWF + GEFS "
        "members: chance of heavy rain and of orange (Stage 33) | fitted on 2026 only, not "
        "registered | [card](ensemble_uncertainty.md) |"
    )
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

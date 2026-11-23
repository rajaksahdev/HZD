"""The feedback loop (Stage 20): compare reports with predictions, check for drift, retrain by
hand, and put the new model in use only if it is better.

One cycle, run by a person (`--run`), writes a short report and a candidate model, and changes
nothing in use:

1. New labels: citizen reports an operator validated (Stage 19), as flood labels. TEST reports
   count only with --include-test (for trying the loop). A report whose rain IMD has not
   published yet (it needs the day after) waits for a later cycle.
2. Compare: the flood model in use against those labels (POD, false alarms, Brier score).
3. Drift: is the latest monsoon unlike the ones the model learned from?
   - Inputs: the population stability index (PSI) of each input, 2025 against earlier
     seasons. Under 0.1 is stable, 0.1 to 0.2 is worth a look, over 0.2 has drifted.
   - Outputs: the share of ward-days the model would flag in each season.
4. Retrain: the same training procedure on the labels plus the new ones. Both procedures are
   scored the same way: trained on years before 2024, tested on the same held-out 2024-2025
   labels, and counted for how often they would warn over the 2025 monsoon.
5. Decide, by a fixed rule written before any candidate exists (PROMOTE_RULE): promote only if
   the candidate catches at least as many held-out floods, has a lower Brier score by at least
   0.002, and warns on no more than 5% more ward-days. With no new labels the candidate is the
   model in use, and there is nothing to promote.

Promotion is a separate step (`--promote`). It needs an operator's password and authenticator
code (Stage 13), refuses a candidate the rule did not pass, copies the candidate into use, and
registers it in MLflow as the new `current` version (Stage 15), so it can be rolled back.

python -m feedback.cycle --run [--report FILE] [--include-test]
python -m feedback.cycle --promote CYCLE_ID --operator NAME
"""

import argparse
import getpass
import json
import shutil
import sys
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from sqlalchemy import func, select

from alerts import operators
from api.config import settings
from api.db import CitizenReportRow, SessionLocal, init_db
from models import flood, registry

IST = timezone(timedelta(hours=5, minutes=30))
CYCLES = settings.data_dir / "feedback"
TEST_FROM = 2024  # held-out years, as in Stage 5
RECENT = 2025  # the latest complete monsoon on disk
PSI_LOOK, PSI_DRIFT = 0.1, 0.2
PROMOTE_RULE = {"min_brier_gain": 0.002, "max_more_warnings": 0.05}


@dataclass
class Cycle:
    id: str
    at: str
    model_in_use: str
    include_test: bool
    reports: dict  # counts by status
    new_labels: int
    waiting: list = field(default_factory=list)  # (date, ward) without rain yet
    compare: dict | None = None  # the model in use on the new labels
    drift: dict = field(default_factory=dict)
    current: dict = field(default_factory=dict)  # held-out scores and season warnings
    candidate: dict = field(default_factory=dict)
    verdict: str = ""
    reasons: list = field(default_factory=list)
    promoted: dict | None = None


# --- Labels from reports --------------------------------------------------------------------


def report_counts(session) -> dict:
    rows = session.execute(
        select(CitizenReportRow.status, CitizenReportRow.is_test, func.count()).group_by(
            CitizenReportRow.status, CitizenReportRow.is_test
        )
    )
    return {f"{'TEST ' if t else ''}{s}": n for s, t, n in rows}


def validated_labels(session, include_test: bool = False) -> pd.DataFrame:
    """Validated reports as ward-day labels; several reports of one ward-day become one, flooded
    if any validated report says so."""
    q = select(CitizenReportRow).where(CitizenReportRow.status == "validated")
    if not include_test:
        q = q.where(CitizenReportRow.is_test.is_(False))
    rows = [
        {
            "date": r.observed_at.astimezone(IST).date(),
            "ward_id": r.ward_id,
            "flooded": int(r.flooding),
        }
        for r in session.scalars(q)
    ]
    if not rows:
        return pd.DataFrame(columns=["date", "ward_id", "flooded"])
    return pd.DataFrame(rows).groupby(["date", "ward_id"], as_index=False)["flooded"].max()


def with_features(labels: pd.DataFrame) -> tuple[pd.DataFrame, list]:
    if labels.empty:
        return labels.assign(year=[]), []
    table = flood.build(labels)
    table["year"] = [d.year for d in table["date"]]
    waiting = [(d.isoformat(), w) for d, w in table.attrs.get("dropped", [])]
    return table, waiting


def merge(base: pd.DataFrame, new: pd.DataFrame) -> pd.DataFrame:
    """Labels plus new ones; a new label replaces an old one for the same ward-day."""
    if new.empty:
        return base
    keys = set(zip(new["date"], new["ward_id"], strict=True))
    kept = base[[(d, w) not in keys for d, w in zip(base["date"], base["ward_id"], strict=True)]]
    return pd.concat([kept, new[base.columns.intersection(new.columns)]], ignore_index=True)


# --- Compare, drift -------------------------------------------------------------------------


def compare(model, meta: dict, table: pd.DataFrame) -> dict | None:
    if table.empty:
        return None
    p = model.predict_proba(table[meta["features"]])[:, 1]
    out = flood.scores(table["flooded"], p >= meta["threshold"], p)
    out["by_ward"] = (
        table.assign(p=p)
        .groupby("ward_id")
        .apply(
            lambda g: {
                "n": len(g),
                "flooded": int(g["flooded"].sum()),
                "mean_p": round(float(g["p"].mean()), 3),
            },
            include_groups=False,
        )
        .to_dict()
    )
    return out


def psi(reference: np.ndarray, current: np.ndarray, bins: int = 10) -> float:
    """Population stability index over the reference's deciles."""
    edges = np.unique(np.quantile(reference, np.linspace(0, 1, bins + 1)))
    if len(edges) < 3:
        return 0.0
    edges[0], edges[-1] = -np.inf, np.inf
    ref = np.histogram(reference, edges)[0] / len(reference)
    cur = np.histogram(current, edges)[0] / len(current)
    ref, cur = np.clip(ref, 1e-4, None), np.clip(cur, 1e-4, None)
    return float(np.sum((cur - ref) * np.log(cur / ref)))


def seasons_on_disk() -> list[int]:
    years = []
    for folder in sorted((settings.processed_dir / "imd").glob("[12][09][0-9][0-9]")):
        months = {p.name for p in folder.iterdir() if p.is_dir()}
        if {"06", "07", "08", "09"} <= months:
            years.append(int(folder.name))
    return years


def drift(model, meta: dict, recent: int = RECENT) -> dict:
    years = [y for y in seasons_on_disk() if y <= recent]
    if recent not in years or len(years) < 2:
        return {"note": f"needs the {recent} monsoon and an earlier one on disk"}
    tables = {y: flood.season_table(y) for y in years}
    ref = pd.concat([t for y, t in tables.items() if y < recent])
    cur = tables[recent]
    inputs = {}
    for name in flood.RAIN + flood.TIDE:
        value = psi(ref[name].to_numpy(), cur[name].to_numpy())
        state = "drifted" if value > PSI_DRIFT else "look" if value > PSI_LOOK else "stable"
        inputs[name] = {
            "psi": round(value, 3),
            "state": state,
            "ref_mean": round(float(ref[name].mean()), 2),
            "recent_mean": round(float(cur[name].mean()), 2),
        }
    flagged = {}
    for y, t in tables.items():
        p = model.predict_proba(t[meta["features"]])[:, 1]
        flagged[y] = {
            "ward_days": len(t),
            "flagged_share": round(float((p >= meta["threshold"]).mean()), 3),
            "mean_p": round(float(p.mean()), 3),
        }
    return {
        "reference_years": [y for y in years if y < recent],
        "recent": recent,
        "inputs": inputs,
        "flagged_by_season": flagged,
    }


# --- Retrain and decide ---------------------------------------------------------------------


def evaluate(
    train_table: pd.DataFrame, test_table: pd.DataFrame, features: list[str], season: int
) -> dict:
    """One training procedure, scored as every procedure is: fit on years before TEST_FROM,
    score the held-out labels, and count season warnings of the model fitted on everything."""
    early = train_table[train_table["year"] < TEST_FROM]
    p = flood.fit(early, features).predict_proba(test_table[features])[:, 1]
    held = flood.scores(test_table["flooded"], p >= flood.THRESHOLD, p)
    final = flood.fit(train_table, features)
    counts = flood.warning_counts(final, features, season, train_table) or {}
    return {
        "held_out": {
            k: held[k]
            for k in ("n", "hits", "misses", "false_alarms", "pod", "far", "csi", "brier")
        },
        "season": {
            k: counts.get(k)
            for k in ("year", "ward_days", "reported", "model_ward_days", "model_caught")
        },
        "trained_on": int(len(train_table)),
        "_model": final,
    }


def decide(new_labels: int, current: dict, candidate: dict) -> tuple[str, list[str]]:
    if new_labels == 0:
        return "no change", ["no new validated labels: the candidate is the model in use"]
    a, b = current["held_out"], candidate["held_out"]
    reasons, ok = [], True
    if b["hits"] < a["hits"]:
        ok = False
        reasons.append(f"catches fewer held-out floods ({b['hits']} against {a['hits']})")
    gain = a["brier"] - b["brier"]
    if gain < PROMOTE_RULE["min_brier_gain"]:
        ok = False
        reasons.append(
            f"Brier score {b['brier']:.4f} against {a['brier']:.4f}: not lower by "
            f"{PROMOTE_RULE['min_brier_gain']}"
        )
    wa, wb = current["season"].get("model_ward_days"), candidate["season"].get("model_ward_days")
    if wa and wb and wb > wa * (1 + PROMOTE_RULE["max_more_warnings"]):
        ok = False
        reasons.append(f"warns on {wb} ward-days of the {RECENT} monsoon against {wa}")
    if ok:
        reasons.append(
            f"Brier {a['brier']:.4f} to {b['brier']:.4f}, held-out hits {a['hits']} to "
            f"{b['hits']}, {RECENT} warnings {wa} to {wb}"
        )
    return ("promote" if ok else "keep current"), reasons


def save_candidate(
    folder: Path, model, features: list[str], table: pd.DataFrame, cycle_id: str, new: int
) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    model.save_model(folder / flood.MODEL_PATH.name)
    meta = {
        "features": features,
        "threshold": flood.THRESHOLD,
        "trained_on_years": sorted(int(y) for y in table["year"].unique()),
        "ward_days": int(len(table)),
        "flooded": int(table["flooded"].sum()),
        "rain_source": "IMD gridded daily, observed",
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "feedback_cycle": cycle_id,
        "new_labels_from_reports": new,
    }
    (folder / flood.META_PATH.name).write_text(json.dumps(meta, indent=2), encoding="utf-8")


def run(include_test: bool = False, now: datetime | None = None) -> Cycle:
    now = now or datetime.now(UTC)
    cycle = Cycle(
        id=f"{now.astimezone(IST):%Y%m%d-%H%M}",
        at=now.isoformat(timespec="seconds"),
        model_in_use=registry.label("flood", "flood_xgb"),
        include_test=include_test,
        reports={},
        new_labels=0,
    )
    model, meta = flood.load_final()
    with SessionLocal() as session:
        cycle.reports = report_counts(session)
        labels_new = validated_labels(session, include_test)
    new_table, cycle.waiting = with_features(labels_new)
    cycle.new_labels = int(len(new_table))
    cycle.compare = compare(model, meta, new_table)
    cycle.drift = drift(model, meta)

    base = flood.labelled_table()
    test = base[base["year"] >= TEST_FROM]
    features = meta["features"]
    current = evaluate(base, test, features, RECENT)
    candidate = evaluate(merge(base, new_table), test, features, RECENT)
    cycle.verdict, cycle.reasons = decide(cycle.new_labels, current, candidate)
    save_candidate(
        CYCLES / cycle.id,
        candidate.pop("_model"),
        features,
        merge(base, new_table),
        cycle.id,
        cycle.new_labels,
    )
    current.pop("_model")
    cycle.current, cycle.candidate = current, candidate
    (CYCLES / cycle.id / "cycle.json").write_text(
        json.dumps(asdict(cycle), indent=1, default=str), "utf-8"
    )
    return cycle


def promote(
    cycle_id: str, operator: str, password: str, code: str, now: datetime | None = None
) -> dict:
    folder = CYCLES / cycle_id
    cycle = json.loads((folder / "cycle.json").read_text("utf-8"))
    if cycle["verdict"] != "promote":
        raise ValueError(
            f"cycle {cycle_id} decided '{cycle['verdict']}': {'; '.join(cycle['reasons'])}"
        )
    if cycle.get("promoted"):
        raise ValueError(f"cycle {cycle_id} was promoted already")
    with SessionLocal.begin() as session:
        try:
            operators.login(session, operator, password, code, now)
        except operators.LoginError:
            session.commit()
            raise
    for path in (flood.MODEL_PATH, flood.META_PATH):
        shutil.copy2(folder / path.name, path)
    version = registry.log(
        "flood",
        params=json.loads((folder / flood.META_PATH.name).read_text("utf-8")),
        metrics={f"held_out_{k}": v for k, v in cycle["candidate"]["held_out"].items()},
        command=f"python -m feedback.cycle --promote {cycle_id}",
        report=folder / "report.md",
    )
    cycle["promoted"] = {
        "by": operator,
        "at": (now or datetime.now(UTC)).isoformat(timespec="seconds"),
        "version": version,
    }
    (folder / "cycle.json").write_text(json.dumps(cycle, indent=1, default=str), "utf-8")
    return cycle["promoted"]


# --- Report ---------------------------------------------------------------------------------


def report(c: Cycle) -> str:
    def f(v, d=3):
        return (
            "n/a"
            if v is None or (isinstance(v, float) and np.isnan(v))
            else (f"{v:.{d}f}" if isinstance(v, float) else str(v))
        )

    waits = ", ".join(f"{d} {w}" for d, w in c.waiting[:5])
    lines = [
        f"# Feedback cycle {c.id}",
        "",
        f"Run {c.at[:16].replace('T', ' ')} UTC. Model in use: {c.model_in_use}. "
        f"TEST reports {'included' if c.include_test else 'left out'}.",
        "",
        f"**Decision: {c.verdict}.** " + " ".join(r[0].upper() + r[1:] + "." for r in c.reasons),
        "",
        "## 1. New labels from citizen reports",
        "",
        "Reports by status: "
        + (", ".join(f"{k} {v}" for k, v in sorted(c.reports.items())) or "none")
        + ".",
        f"Validated reports usable as labels: {c.new_labels}."
        + (f" Waiting for IMD rain: {len(c.waiting)} ({waits})." if c.waiting else ""),
        "",
        "## 2. The model in use against the new labels",
        "",
    ]
    if c.compare:
        k = c.compare
        lines += [
            f"{k['n']} ward-days: {k['hits']} floods caught, {k['misses']} missed, "
            f"{k['false_alarms']} false alarms, {k['correct_no']} correctly quiet; "
            f"POD {f(k['pod'], 2)}, FAR "
            f"{f(k['far'], 2)}, Brier {f(k['brier'])}.",
            "",
        ]
    else:
        lines += ["No validated reports yet, so nothing to compare.", ""]
    lines += ["## 3. Drift", ""]
    d = c.drift
    if "inputs" in d:
        lines += [
            f"Inputs in the {d['recent']} monsoon against {d['reference_years'][0]}-"
            f"{d['reference_years'][-1]} (PSI: under {PSI_LOOK} stable, over {PSI_DRIFT} drifted):",
            "",
            "| Input | PSI | State | Earlier mean | Recent mean |",
            "|---|---|---|---|---|",
        ]
        lines += [
            f"| {n} | {v['psi']} | {v['state']} | {v['ref_mean']} | {v['recent_mean']} |"
            for n, v in d["inputs"].items()
        ]
        lines += [
            "",
            "How often the model in use would flag a ward-day, by monsoon:",
            "",
            "| Season | Ward-days | Flagged | Mean probability |",
            "|---|---|---|---|",
        ]
        lines += [
            f"| {y} | {v['ward_days']} | {v['flagged_share']:.1%} | {v['mean_p']} |"
            for y, v in d["flagged_by_season"].items()
        ]
        lines.append("")
    else:
        lines += [d.get("note", "Drift not measured."), ""]
    lines += [
        "## 4. Retraining",
        "",
        f"Both procedures trained on years before {TEST_FROM} and scored on the same "
        f"{c.current['held_out']['n']} held-out labelled ward-days ({TEST_FROM}-2025); season "
        f"warnings from each model fitted on all its labels, over the {RECENT} monsoon.",
        "",
        "| | Trained on | Hits | Misses | False alarms | POD | CSI | Brier | Ward-days warned in "
        f"{RECENT} | Reported floods caught |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for name, m in (("In use", c.current), ("Candidate", c.candidate)):
        h, s = m["held_out"], m["season"]
        lines.append(
            f"| {name} | {m['trained_on']} | {h['hits']} | {h['misses']} | {h['false_alarms']} | "
            f"{f(h['pod'], 2)} | {f(h['csi'], 2)} | {f(h['brier'])} | {s.get('model_ward_days')} | "
            f"{s.get('model_caught')} of {s.get('reported')} |"
        )
    lines += [
        "",
        "Rule, fixed before the candidate was trained: promote only if it catches at least as "
        "many held-out floods, lowers the Brier score by at least "
        f"{PROMOTE_RULE['min_brier_gain']}, and warns on at most "
        f"{PROMOTE_RULE['max_more_warnings']:.0%} more ward-days.",
        "",
        "## 5. Next",
        "",
    ]
    if c.verdict == "promote":
        lines.append(
            f"An operator can put the candidate in use: `python -m feedback.cycle --promote {c.id} "
            "--operator NAME`. It becomes the new `current` flood version in MLflow."
        )
    else:
        lines.append(
            "Nothing to put in use. The candidate is kept in "
            f"`data/feedback/{c.id}/` for the record."
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--include-test", action="store_true")
    parser.add_argument("--report", type=Path)
    parser.add_argument("--promote", metavar="CYCLE_ID")
    parser.add_argument("--operator")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    init_db()
    if args.run:
        c = run(args.include_test)
        text = report(c)
        (CYCLES / c.id / "report.md").write_text(text, "utf-8")
        if args.report:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(text, "utf-8")
        print(f"cycle {c.id}: {c.verdict}. " + "; ".join(c.reasons))
        print(f"report: {args.report or CYCLES / c.id / 'report.md'}")
    if args.promote:
        if not args.operator:
            print("--operator NAME is needed")
            return 2
        password = getpass.getpass(f"Password for {args.operator}: ")
        code = input("Authenticator code: ")
        try:
            done = promote(args.promote, args.operator, password, code)
        except (operators.LoginError, ValueError) as exc:
            print(f"Not promoted: {exc}")
            return 1
        print(f"promoted: flood v{done['version']}, by {done['by']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

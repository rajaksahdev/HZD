"""The final report's score tables (Stage 43), made from docs/model_cards/scoreboard.json so no
number in them is typed by hand.

python -m scripts.report_tables            print the tables
python -m scripts.report_tables --write    put them between the markers in docs/report_plan2.md

tests/test_report_tables.py fails when the report and the scoreboard disagree.
"""

import argparse
import json
import sys
from pathlib import Path

from api.config import ROOT

SCOREBOARD = ROOT / "docs" / "model_cards" / "scoreboard.json"
REPORT = ROOT / "docs" / "report_plan2.md"
START, END = (
    "<!-- tables:start (python -m scripts.report_tables --write) -->",
    "<!-- tables:end -->",
)

NAMES = {
    "rule_imd": "rain rule, IMD rain",
    "rule_era5": "rain rule, ERA5 rain",
    "heavy_rain_imd": "heavy rain anywhere (IMD)",
    "ward_flood_v1": "flood v1 (ward, Stage 5)",
    "flood_v2": "**flood v2** (cell, Stage 31)",
    "slope_only": "steep slope only",
    "local_p99": "rain above the cell's 99th percentile",
    "landslide_v2": "**landslide v2** (Stage 32a)",
    "ward_landslide_v1": "landslide v1 (ward, Stage 15)",
}
PACKS = [
    "mumbai",
    "uttarakhand_alaknanda",
    "himachal_kullu_mandi",
    "sikkim",
    "wayanad",
    "nepal_bagmati",
]
PER_PACK = {
    "flood": ["rule_imd", "heavy_rain_imd", "ward_flood_v1", "flood_v2"],
    "landslide": ["rule_imd", "rule_era5", "slope_only", "local_p99", "landslide_v2"],
}


def pct(x) -> str:
    return "–" if x is None else f"{x * 100:.0f}%"


def tables(board: dict) -> str:
    ts = board["testset"]
    out = [
        f"Test set: {ts['test'][0]} to {ts['test'][-1]} (frozen before scoring, fingerprint "
        f"`{ts['fingerprint'][:12]}`), scored {board['generated']} with `{board['command']}`.",
        "",
        "**Event days caught, all packs together** (a day counts when the method put the "
        "event's cells at orange or red; 90% range by bootstrap):",
        "",
        "| Hazard | Method | Caught | Share | 90% range |",
        "| --- | --- | ---: | ---: | --- |",
    ]
    for hazard, methods in board["pooled"].items():
        for m, d in methods.items():
            lo, hi = d["pod_90"]
            out.append(
                f"| {hazard} | {NAMES.get(m, m)} | {d['hits']} of {d['scored']} | "
                f"{pct(d['pod'])} | {pct(lo)}–{pct(hi)} |"
            )
    out += [
        "",
        "**Per pack: what each method catches, and what it costs** (warned: share of monsoon "
        "days with any orange cell; area: mean share of the pack's cells at orange or above):",
        "",
        "| Pack | Hazard | Method | Caught | Warned days | Area |",
        "| --- | --- | --- | ---: | ---: | ---: |",
    ]
    for pack in PACKS:
        result = (board["packs"].get(pack) or {}).get("result") or {}
        for hazard, methods in PER_PACK.items():
            for m in methods:
                d = (result.get(hazard) or {}).get(m)
                if not isinstance(d, dict) or not (d.get("events") or {}).get("scored"):
                    continue
                e, s = d["events"], d.get("season") or {}
                out.append(
                    f"| {pack} | {hazard} | {NAMES.get(m, m)} | {e['hits']} of "
                    f"{e['scored']} | {pct(s.get('warn_rate'))} | "
                    f"{pct(s.get('mean_warned_share'))} |"
                )
    return "\n".join(out) + "\n"


def load() -> dict:
    return json.loads(SCOREBOARD.read_text(encoding="utf-8"))


def block_in(report: str) -> str:
    if START not in report or END not in report:
        raise ValueError("the report has no table markers")
    return report.split(START, 1)[1].split(END, 1)[0].strip("\n") + "\n"


def write(path: Path = REPORT) -> None:
    report = path.read_text(encoding="utf-8")
    block_in(report)  # markers present
    head, rest = report.split(START, 1)
    tail = rest.split(END, 1)[1]
    path.write_text(f"{head}{START}\n{tables(load())}{END}{tail}", encoding="utf-8", newline="\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    if args.write:
        write()
        print(f"Wrote the tables into {REPORT.relative_to(ROOT)}")
    else:
        print(tables(load()))
    return 0


if __name__ == "__main__":
    sys.exit(main())

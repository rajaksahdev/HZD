"""Command line for the time machine. See replay/__init__.py."""

import argparse
import sys
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

import regions
from replay import baseline, db, run

LEVEL = {0: "green", 1: "yellow", 2: "orange", 3: "red"}


def _ahead(n) -> str:
    return "on the day" if n == 0 else f"{n} day{'s' if n > 1 else ''} ahead"


def report(tables: dict[str, pd.DataFrame], command: str) -> str:
    lines = [
        "# Time machine: event replays per cell (Stage 29a)",
        "",
        f"Generated {datetime.now(UTC):%Y-%m-%d} by `{command}`. Every replay is TEST and lives "
        "in the replay database.",
        "",
        "Each labelled event day since May 2024 (`events`, Stage 28) was replayed as issued at "
        f"00:00 IST on the day and 1 and 2 days before, with the {run.MODEL} run issued at least "
        "6 h earlier and ERA5 as the rain observed so far. The rule is the baseline "
        f"(`replay/baseline.py`): IMD daily classes {baseline.FLOOD_MM} mm for floods, adjusted by "
        f"HAND; three-day rain {baseline.SLIDE_MM} mm for landslides, adjusted by slope.",
        "",
        "Lead time = the largest lead at which the event's cells were orange or red, with every "
        "shorter lead also orange or red.",
        "",
    ]
    for region, table in tables.items():
        lines += [f"## {region}", ""]
        if table.empty:
            lines += ["No labelled events since May 2024.", ""]
            continue
        lines += [
            "| Event day | Hazard | Event cells | On the day | 1 day ahead | 2 days ahead "
            "| Lead time | Pack cells orange+ on the day |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for (day, hazard), g in table.groupby(["event_day", "hazard"]):
            by_lead = {int(r.lead_days): r for r in g.itertuples()}
            cells = []
            for lead in run.LEADS:
                r = by_lead.get(lead)
                if r is None or pd.isna(r.run_id):
                    cells.append("no run")
                else:
                    cells.append(f"{LEVEL[int(r.max_level)]} ({int(r.cells_orange)} orange+)")
            orange = {lead: (r is not None and not pd.isna(r.run_id) and r.max_level >= 2)
                      for lead, r in ((k, by_lead.get(k)) for k in run.LEADS)}  # fmt: skip
            lead = run.lead_time(orange)
            lead_text = "not warned" if lead is None else _ahead(lead)
            day0 = by_lead.get(0)
            pack = int(day0.pack_orange) if day0 is not None and not pd.isna(day0.run_id) else "-"
            n_cells = int(g["event_cells"].dropna().max()) if g["event_cells"].notna().any() else 0
            lines.append(
                f"| {day} | {hazard} | {n_cells} | {' | '.join(cells)} | {lead_text} | {pack} |"
            )
        lines.append("")
    lines += [
        "## Reading this",
        "",
        "- Orange+ on the event's cells is a hit; the last column shows how much else was "
        "orange+ that day (a wide warning is cheap to hit). Stage 30 scores both properly.",
        "- ERA5 as 'rain so far' is a stand-in: a live system would use gauges and radar.",
        "- Mumbai flood labels are per ward, so 'event cells' include dry high ground.",
        "- ERA5 smooths Mumbai's extremes over 25 km: about 38 mm on 2 July 2019, when gauges "
        "had about 375 mm. Observed rain therefore rarely reaches the very heavy class there; "
        "the forecast often had more (102 mm for 19 Aug 2025, two days ahead).",
        "- Days are IST calendar days. An evening event (Kedarnath route, 31 Jul 2024, 19:30 "
        "IST) has much of its rain counted on the next day.",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="HazardLens time machine (TEST only)")
    parser.add_argument("--region", choices=regions.names())
    parser.add_argument("--at", type=datetime.fromisoformat, help="issue time with zone")
    parser.add_argument("--mode", default="forecast",
                        choices=["forecast", "observed_as_forecast"])  # fmt: skip
    parser.add_argument("--scale", type=float, default=1.0)
    parser.add_argument("--shift-days", type=int, default=0)
    parser.add_argument("--shift-dir", choices=["N", "NE", "E", "SE", "S", "SW", "W", "NW"])
    parser.add_argument("--events", action="store_true", help="replay every labelled event")
    parser.add_argument("--report", type=Path, help="with --events: write a Markdown report")
    args = parser.parse_args(argv)
    if not args.events and not (args.region and args.at):
        parser.error("give --region and --at, or --events")
    if args.at is not None and args.at.tzinfo is None:
        parser.error("--at needs a time zone, e.g. 2025-08-19T00:00+05:30")
    if args.shift_days < 0:
        parser.error("--shift-days must be 0 or more (a negative shift would use the future)")
    db.init()
    if args.events:
        names = [args.region] if args.region else regions.names()
        tables = {}
        for name in names:
            tables[name] = run.replay_events(regions.load(name))
            print(f"{name}: {len(tables[name])} event replays")
        if args.report:
            command = "python -m replay --events --report " + args.report.as_posix()
            args.report.write_text(report(tables, command), encoding="utf-8")
            print(f"wrote {args.report}")
        return 0
    info = run.replay(regions.load(args.region), args.at, mode=args.mode, scale=args.scale,
                      shift_days=args.shift_days, shift_dir=args.shift_dir)  # fmt: skip
    for key, value in info.items():
        print(f"{key}: {value}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

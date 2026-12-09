"""Drills (Stage 40). Every drill alert is TEST and approved by the drill operator.

python -m drills run --ward K-W --level red --watch 15     start, deliver, watch 15 min, report
python -m drills start --ward K-W --level orange [--hazard flood] [--minutes 60]
python -m drills update ALERT_ID --level red
python -m drills cancel ALERT_ID [--reason "drill ended"]
python -m drills watch ALERT_ID --minutes 10
python -m drills report ALERT_ID                          docs/drills/drill-ALERT_ID.md
"""

import argparse
import sys

from api.db import engine
from drills import report, run


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m drills",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("run", "start"):
        p = sub.add_parser(name)
        p.add_argument("--ward", required=True)
        p.add_argument("--hazard", default="flood", choices=run.HAZARDS)
        p.add_argument("--level", default="orange", choices=run.LEVELS)
        p.add_argument("--minutes", type=int, default=60, help="how long the drill alert lasts")
        if name == "run":
            p.add_argument("--watch", type=float, default=15, help="minutes to watch")
    p = sub.add_parser("update")
    p.add_argument("alert_id")
    p.add_argument("--level", required=True, choices=run.LEVELS)
    p = sub.add_parser("cancel")
    p.add_argument("alert_id")
    p.add_argument("--reason", default="drill ended")
    p = sub.add_parser("watch")
    p.add_argument("alert_id")
    p.add_argument("--minutes", type=float, default=10)
    p = sub.add_parser("report")
    p.add_argument("alert_id")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")

    if args.cmd in ("run", "start"):
        alert = run.start(args.ward, args.hazard, args.level, args.minutes)
        print(
            f"Drill {alert.alert_id}: TEST {alert.severity.value} {alert.hazard.value}, ward "
            f"{alert.ward_id}, until {alert.expires_at:%H:%M} UTC, approved by the drill operator"
        )
        counts = run.deliver(alert.alert_id)
        print(
            "Delivered: "
            + (", ".join(f"{c} {s} {n}" for (c, s), n in sorted(counts.items())) or "nothing")
        )
        if args.cmd == "start":
            return 0
        run.watch(alert.alert_id, args.watch)
        args.alert_id = alert.alert_id
    elif args.cmd == "update":
        alert = run.update(args.alert_id, args.level)
        print(f"Drill {alert.alert_id} #{alert.sequence}: now {alert.severity.value}")
        run.deliver(alert.alert_id)
        return 0
    elif args.cmd == "cancel":
        alert = run.cancel(args.alert_id, args.reason)
        print(f"Drill {alert.alert_id} #{alert.sequence}: cancelled")
        run.deliver(alert.alert_id)
        return 0
    elif args.cmd == "watch":
        run.watch(args.alert_id, args.minutes)
    with engine.connect() as conn:
        print(f"Report: {report.write(conn, args.alert_id)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

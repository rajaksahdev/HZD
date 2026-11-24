"""Reviewing citizen reports (Stage 19): a person decides which reports are true.

The security checklist: "Citizen labels approved by a person before any retraining." Only a
validated report becomes a label (Stage 20 reads `--labels`). Validating or rejecting needs an
operator's password and authenticator code, as approving a red alert does (Stage 13).

python -m reports.review --pending               # newest first, highest score first
python -m reports.review --show ID
python -m reports.review --validate ID --operator NAME [--note TEXT]
python -m reports.review --reject ID --operator NAME --note TEXT
python -m reports.review --rescore               # after more reports arrived nearby
python -m reports.review --labels [--out FILE]   # validated reports as flood labels
python -m reports.review --purge-photos          # photos older than 90 days
"""

import argparse
import csv
import getpass
import json
import sys
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from alerts import operators
from api.config import settings
from api.db import CitizenReportRow, SessionLocal, init_db
from reports import intake, photos

IST = timezone(timedelta(hours=5, minutes=30))
PHOTO_DAYS = 90
LABELS_OUT = settings.data_dir / "reports" / "validated_labels.csv"


def decide(
    session: Session,
    report_id: str,
    operator: str,
    password: str,
    code: str,
    valid: bool,
    note: str | None = None,
    now: datetime | None = None,
) -> CitizenReportRow:
    now = now or datetime.now(UTC)
    if session.get(CitizenReportRow, report_id) is None:
        raise ValueError(f"no report {report_id}")
    if not valid and not (note or "").strip():
        raise ValueError("a reason is needed to reject a report")
    try:
        operators.login(session, operator, password, code, now)
    except operators.LoginError:
        session.commit()  # keep the failure count, as the alert engine does
        raise
    return decide_as(session, report_id, operator, valid, note, now)


def decide_as(
    session: Session,
    report_id: str,
    operator: str,
    valid: bool,
    note: str | None = None,
    now: datetime | None = None,
) -> CitizenReportRow:
    """Validate or reject for an operator whose two factors the caller has just checked."""
    now = now or datetime.now(UTC)
    row = session.get(CitizenReportRow, report_id)
    if row is None:
        raise ValueError(f"no report {report_id}")
    if not valid and not (note or "").strip():
        raise ValueError("a reason is needed to reject a report")
    row.status = "validated" if valid else "rejected"
    row.reviewed_by, row.reviewed_at, row.review_note = operator, now, (note or None)
    return row


def labels(session: Session, out: Path) -> int:
    """Validated reports in the columns of labels/flood_events.csv, for Stage 20 to merge."""
    rows = session.scalars(
        select(CitizenReportRow)
        .where(CitizenReportRow.status == "validated")
        .order_by(CitizenReportRow.observed_at)
    ).all()
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "date",
                "ward_id",
                "flooded",
                "location",
                "lat",
                "lon",
                "evidence",
                "source_url",
                "confidence",
                "reviewed",
                "notes",
            ]
        )
        for r in rows:
            day = r.observed_at.astimezone(IST).date().isoformat()
            evidence = "citizen_report" + ("_photo" if r.photo else "")
            w.writerow(
                [
                    day,
                    r.ward_id,
                    int(r.flooding),
                    "",
                    r.lat,
                    r.lon,
                    evidence,
                    f"hazardlens:report:{r.id}",
                    "medium",
                    "yes",
                    f"validated by {r.reviewed_by}; score {r.score:.2f}",
                ]
            )
    return len(rows)


def purge_photos(session: Session, now: datetime | None = None) -> int:
    now = now or datetime.now(UTC)
    n = 0
    for r in session.scalars(
        select(CitizenReportRow).where(
            CitizenReportRow.photo.is_not(None),
            CitizenReportRow.created_at < now - timedelta(days=PHOTO_DAYS),
        )
    ):
        path = photos.FOLDER / r.photo
        if path.exists():
            path.unlink()
        r.photo = None
        n += 1
    return n


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--pending", action="store_true")
    parser.add_argument("--show")
    parser.add_argument("--validate")
    parser.add_argument("--reject")
    parser.add_argument("--operator")
    parser.add_argument("--note")
    parser.add_argument("--rescore", action="store_true")
    parser.add_argument("--labels", action="store_true")
    parser.add_argument("--out", type=Path, default=LABELS_OUT)
    parser.add_argument("--purge-photos", action="store_true")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    init_db()
    if args.pending:
        with SessionLocal() as session:
            rows = session.scalars(
                select(CitizenReportRow)
                .where(CitizenReportRow.status == "pending")
                .order_by(CitizenReportRow.score.desc(), CitizenReportRow.created_at.desc())
            )
            for r in rows:
                what = f"flooding {r.water_level_cm or '?'} cm" if r.flooding else "no flooding"
                print(
                    f"{r.id}  {r.score:.2f}  {r.ward_id:4} {r.observed_at:%Y-%m-%d %H:%M}  "
                    f"{what:18} {'photo' if r.photo else '':5} {(r.text or '')[:40]}"
                )
    if args.show:
        with SessionLocal() as session:
            r = session.get(CitizenReportRow, args.show)
            if r is None:
                print(f"no report {args.show}")
                return 1
            print(
                json.dumps(
                    {
                        "id": r.id,
                        "ward": r.ward_id,
                        "at": r.observed_at.isoformat(),
                        "lat": r.lat,
                        "lon": r.lon,
                        "flooding": r.flooding,
                        "water_level_cm": r.water_level_cm,
                        "note": r.text,
                        "photo": str(photos.FOLDER / r.photo) if r.photo else None,
                        "score": r.score,
                        "parts": json.loads(r.score_parts),
                        "status": r.status,
                    },
                    indent=1,
                    ensure_ascii=False,
                )
            )
    if args.validate or args.reject:
        if not args.operator:
            print("--operator NAME is needed")
            return 2
        password = getpass.getpass(f"Password for {args.operator}: ")
        code = input("Authenticator code: ")
        with SessionLocal.begin() as session:
            try:
                r = decide(
                    session,
                    args.validate or args.reject,
                    args.operator,
                    password,
                    code,
                    bool(args.validate),
                    args.note,
                )
            except (operators.LoginError, ValueError) as exc:
                print(f"Not done: {exc}")
                return 1
            print(f"{r.id}: {r.status} by {r.reviewed_by}")
    if args.rescore:
        with SessionLocal.begin() as session:
            print(f"{intake.rescore(session)} pending reports scored again")
    if args.labels:
        with SessionLocal() as session:
            print(f"{labels(session, args.out)} validated reports -> {args.out}")
    if args.purge_photos:
        with SessionLocal.begin() as session:
            print(f"{purge_photos(session)} photos older than {PHOTO_DAYS} days deleted")
    return 0


if __name__ == "__main__":
    sys.exit(main())

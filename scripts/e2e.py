"""End-to-end run (Stage 23): forecast to local-language alert to citizen report to model update,
in one run, with each step timed.

The story is a TEST hindcast of 19 Aug 2025, a real Mumbai flood day (10 wards in the labels):

1. forecast  18 Aug, 00:00 IST: the day-ahead flood run from forecasts archived then (Stage 7).
2. alert     the engine's rules (Stage 13). Every ward is over its false-alarm target, so every
             draft waits for an operator.
3. approve   00:30 IST: an operator on the console (Stage 22) approves F-N (Sion, Matunga) and
             rejects the rest. Delivery runs at once: CAP feed, an SMS in Marathi, a web push
             in Hindi, received and decrypted by a stand-in browser push service (Stage 18).
4. language  the alert as text, picture card and speech in Marathi and Hindi (Stage 16).
5. reports   19 Aug, 19:00 IST: three people in F-N report flooding, one with a photo. Stored,
             photo metadata removed, scored (Stage 19).
6. validate  the operator validates them, password and authenticator code.
7. update    the feedback cycle (Stage 20) turns them into labels, checks drift, retrains and
             applies the fixed promotion rule, whose verdict is recorded as it is. Then a drill
             promotion puts the candidate in use anyway, rule bypassed and labelled so, in a
             sandbox. The ward is scored again with the new version.

The sandbox is a copy of the flood model and an empty MLflow store under
data/e2e/sandbox. The model in use, data/mlflow and data/feedback are not touched: TEST labels
never train the real model. Reports are submitted through the same function the API uses
(reports.intake.submit), with the hindcast time, since the API takes only reports from the last
48 hours.

Each run first removes the previous end-to-end run's runs, messages, deliveries, reports and
operator, so it can be repeated.

python -m scripts.e2e [--report docs/e2e.md]
"""

import argparse
import json
import os
import secrets
import shutil
import sys
import time
import warnings
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path

from api.config import ROOT, settings

IST = timezone(timedelta(hours=5, minutes=30))
DAY = date(2025, 8, 19)
LEAD = 1  # days ahead
RUN_ID = f"e2e-{DAY:%Y%m%d}-lead{LEAD}d"
WARD = "F-N"
APPROVED_AT = datetime(2025, 8, 18, 0, 30, tzinfo=IST)  # the night shift, 30 min after the run
REPORTED_AT = datetime(2025, 8, 19, 19, 0, tzinfo=IST)
PLACES = [  # (device, lat, lon, water level cm, photo, minutes before REPORTED_AT)
    ("e2e-device-sion-0001", 19.0349, 72.8600, 40, True, 90),  # Gandhi Market
    ("e2e-device-sion-0002", 19.0317, 72.8577, 60, False, 75),  # King's Circle
    ("e2e-device-sion-0003", 19.0333, 72.8590, 30, False, 45),
]
SMS = ("+919000000301", "mr")  # simulated gateway only
PUSH_LANG = "hi"
OPERATOR = "e2e-operator"
OUT = settings.data_dir / "e2e"
SANDBOX = OUT / "sandbox"


def ist(when: datetime | None) -> str | None:
    return when.astimezone(IST).strftime("%d %b %Y %H:%M IST") if when else None


class Steps:
    """Wall-clock time of each step, with the time in the story it stands for."""

    def __init__(self):
        self.rows: list[dict] = []

    @contextmanager
    def step(self, name: str, story_at: datetime | None, stage: str):
        row = {"step": name, "stage": stage, "story_at": ist(story_at), "done": []}
        self.rows.append(row)
        when = f", as at {row['story_at']}" if story_at else ""
        print(f"[{len(self.rows)}] {name} ({stage}){when}", flush=True)
        began = time.perf_counter()
        try:
            yield row
        finally:
            row["seconds"] = round(time.perf_counter() - began, 2)
            for line in row["done"]:
                print(f"    {line}")
            print(f"    {row['seconds']} s", flush=True)


class Authenticator:
    """The operator's authenticator app: each code is newer than the last one used."""

    def __init__(self, secret: str):
        self.secret, self.last = secret, 0

    def code(self) -> str:
        from alerts import operators

        while True:
            now = operators.step_of(datetime.now(UTC))
            step = max(now - 1, self.last + 1)
            if step <= now + 1:
                break
            time.sleep(2)  # a code per 30 s step; wait for the next one
        self.last = step
        return operators.code_at(self.secret, step)


@contextmanager
def sandbox(folder):
    """Point the flood model, the model registry and the feedback cycles at a copy."""
    from feedback import cycle
    from models import flood, registry

    if folder.exists():
        shutil.rmtree(folder)
    models = folder / "models"
    models.mkdir(parents=True)
    for path in (flood.MODEL_PATH, flood.META_PATH):
        shutil.copy2(path, models / path.name)
    saved = [
        (flood, "MODEL_PATH", models / flood.MODEL_PATH.name),
        (flood, "META_PATH", models / flood.META_PATH.name),
        (registry, "MODELS_DIR", models),
        (registry, "STORE", folder / "mlflow"),
        (cycle, "CYCLES", folder / "feedback"),
    ]
    old = [(m, name, getattr(m, name)) for m, name, _ in saved]
    for m, name, value in saved:
        setattr(m, name, value)
    try:
        yield folder
    finally:
        for m, name, value in old:
            setattr(m, name, value)


def cleanup() -> None:
    from sqlalchemy import text

    from api.db import engine
    from models import risk
    from reports import intake

    devices = [intake.device_hash(d) for d, *_ in PLACES]
    with engine.begin() as conn:
        alerts = (
            conn.execute(
                text("SELECT DISTINCT alert_id FROM alert_messages WHERE run_id LIKE 'e2e-%'")
            )
            .scalars()
            .all()
        )
        conn.execute(text("DELETE FROM deliveries WHERE alert_id = ANY(:a)"), {"a": alerts})
        conn.execute(text("DELETE FROM alert_messages WHERE run_id LIKE 'e2e-%'"))
        conn.execute(
            text("DELETE FROM citizen_reports WHERE is_test AND device = ANY(:d)"), {"d": devices}
        )
        conn.execute(text("DELETE FROM operators WHERE name = :o"), {"o": OPERATOR})
    for r in risk.list_runs():
        if r["run_id"].startswith("e2e-"):
            risk.delete_run(r["run_id"])


def run() -> dict:
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
    warnings.filterwarnings("ignore", message=".*httpx.*")
    os.environ["DELIVERY_ALLOW_LOCAL_PUSH"] = "1"  # web push to the local stand-in only

    from fastapi.testclient import TestClient
    from sqlalchemy import select

    from alerts import engine as alert_engine
    from alerts import operators
    from api import main as api_main
    from api.db import CitizenReportRow, SessionLocal, init_db
    from console.app import HEADER, Clock, create_app, deliver_now
    from delivery import subscribers as subs
    from delivery.channels import OUT as SMS_OUT
    from delivery.channels import mask_phone
    from delivery.testpush import Receiver
    from models import replay, risk
    from reports import intake, photos, review
    from scripts.demo import _demo_photo

    init_db()
    cleanup()
    OUT.mkdir(parents=True, exist_ok=True)
    steps = Steps()
    result: dict = {"day": DAY.isoformat(), "ward": WARD, "started": datetime.now(UTC)}
    api = TestClient(api_main.app)
    began = time.perf_counter()

    # 1. Forecast ------------------------------------------------------------------------------
    issued = replay.issue_time(DAY, LEAD)
    with steps.step("forecast", issued, "Stages 4-7, 11") as s:
        forecast = risk.compute(
            DAY,
            "forecast",
            now=issued,
            rain=replay.ReplayRain(issued),
            run_id=RUN_ID,
            rain_source=f"forecast-lead{LEAD}d (end-to-end run)",
        )
        risk.save(forecast)
        levels: dict[str, int] = {}
        for r in forecast["risks"]:
            levels[r.severity.value] = levels.get(r.severity.value, 0) + 1
        mine = next(r for r in forecast["risks"] if r.ward_id == WARD)
        result["forecast"] = {
            "run_id": RUN_ID,
            "model": forecast["run"]["model"],
            "levels": levels,
            "ward_probability": mine.probability,
            "ward_level": mine.severity.value,
            "ward_trust": mine.trust.value,
            "inputs": forecast["run"]["note"],
        }
        s["done"].append(f"run {RUN_ID}: {levels}; {WARD} p={mine.probability} {mine.severity}")

    # 2. Alert rules ---------------------------------------------------------------------------
    with steps.step("alert rules", issued, "Stage 13") as s:
        out = alert_engine.process_run(RUN_ID, now=issued)
        result["alerts"] = {
            "sent_at_once": len(out["issued"]),
            "waiting": len(out["pending"]),
            "reasons": sorted({p[3] for p in out["pending"]}),
        }
        s["done"].append(f"{len(out['issued'])} sent at once, {len(out['pending'])} waiting")

    # 3. Operator approves; delivery -----------------------------------------------------------
    password = secrets.token_urlsafe(18)
    with SessionLocal.begin() as session:
        secret = operators.add(session, OPERATOR, password)
        subs.subscribe(session, "sms", {"number": SMS[0]}, [WARD], SMS[1], consent=True)
    authenticator = Authenticator(secret)
    delivered: dict = {}

    def timed_deliver(alert_id: str, at: datetime) -> dict:
        t = time.perf_counter()
        counts = deliver_now(alert_id, at)
        delivered[alert_id] = round(time.perf_counter() - t, 2)
        return counts

    with Receiver() as receiver:
        subscription = receiver.subscription("e2e")
        api.post(
            "/v1/push/subscribe",
            json={
                "subscription": subscription,
                "wards": [WARD],
                "lang": PUSH_LANG,
                "consent": True,
            },
        ).raise_for_status()
        console = TestClient(
            create_app(Clock(APPROVED_AT), deliver=timed_deliver), base_url="http://127.0.0.1"
        )
        h = {HEADER: "1"}
        with steps.step("operator approves", APPROVED_AT, "Stage 22") as s:
            login = {"name": OPERATOR, "password": password, "code": authenticator.code()}
            console.post("/api/login", json=login, headers=h).raise_for_status()
            view = console.get("/api/overview").json()
            draft = next(w for w in view["waiting"] if w["ward_id"] == WARD)
            others = [w["id"] for w in view["waiting"] if w["id"] != draft["id"]]
            sent = console.post(
                "/api/approve", json={"message_ids": [draft["id"]]}, headers=h
            ).json()
            approved = sent["results"][0]
            if not approved["ok"]:
                raise RuntimeError(f"approval refused: {approved}")
            alert_id = approved["alert_id"]
            if others:
                console.post(
                    "/api/reject",
                    json={"message_ids": others, "reason": "end-to-end run: one ward only"},
                    headers=h,
                ).raise_for_status()
            view = console.get("/api/overview").json()
            reach = next(a["reach"] for a in view["active"] if a["alert_id"] == alert_id)
            console.post("/api/logout", headers=h)
            result["approve"] = {
                "alert_id": alert_id,
                "draft_reasons": draft["reasons"],
                "severity": draft["severity"],
                "rejected_others": len(others),
                "delivery": sent["delivery"][alert_id],
                "delivery_seconds": delivered.get(alert_id),
                "reach": reach,
            }
            s["done"].append(
                f"approved {alert_id} ({draft['severity']}: {'; '.join(draft['reasons'])}); "
                f"rejected {len(others)} others"
            )
            s["done"].append(
                f"delivery {sent['delivery'][alert_id]} in {delivered.get(alert_id)} s; reach "
                f"{reach['reached']} of {reach['subscribers']} + CAP feed {reach['cap_feed']}"
            )
        pushed = receiver.messages()
        api.post("/v1/push/unsubscribe", json={"endpoint": subscription["endpoint"]})
    os.environ.pop("DELIVERY_ALLOW_LOCAL_PUSH", None)

    sms = []
    outbox = SMS_OUT / "sms_outbox.jsonl"
    if outbox.exists():
        for line in outbox.read_text("utf-8").splitlines():
            record = json.loads(line)
            if record["alert"].startswith(alert_id) and record["to"] == mask_phone(SMS[0]):
                sms.append(record)
    result["received"] = {
        "sms": sms[-1] if sms else None,
        "push": [
            {
                "title": m["payload"].get("title"),
                "body": m["payload"].get("body"),
                "lang": m["payload"].get("lang"),
                "vapid": m["vapid"],
            }
            for m in pushed
        ],
    }

    # 4. Local language: text, card, speech --------------------------------------------------
    folder = OUT / "alert"
    folder.mkdir(parents=True, exist_ok=True)
    with steps.step("local language", APPROVED_AT, "Stage 16") as s:
        texts = {}
        for lang in ("mr", "hi"):
            t = api.get(f"/v1/alerts/{alert_id}/text", params={"lang": lang})
            t.raise_for_status()
            texts[lang] = t.json()
            card = api.get(f"/v1/alerts/{alert_id}/card.svg", params={"lang": lang})
            card.raise_for_status()
            (folder / f"card_{lang}.svg").write_text(card.text, encoding="utf-8")
        t = time.perf_counter()
        audio = api.get(f"/v1/alerts/{alert_id}/audio.wav", params={"lang": "mr"})
        audio.raise_for_status()
        (folder / "audio_mr.wav").write_bytes(audio.content)
        result["language"] = {
            "texts": {
                k: {"headline": v["headline"], "instruction": v["instruction"]}
                for k, v in texts.items()
            },
            "audio_seconds_to_make": round(time.perf_counter() - t, 2),
            "audio_bytes": len(audio.content),
            "files": sorted(p.name for p in folder.iterdir()),
        }
        s["done"].append(f"mr: {texts['mr']['headline']}")
        s["done"].append(f"hi: {texts['hi']['headline']}")
        s["done"].append(f"cards and Marathi speech in {folder.relative_to(ROOT).as_posix()}")

    # 5. Citizen reports -----------------------------------------------------------------------
    with steps.step("citizen reports", REPORTED_AT, "Stage 19") as s:
        photo = _demo_photo()
        rows = []
        with SessionLocal.begin() as session:
            for device, lat, lon, level, with_photo, ago in PLACES:
                row = intake.submit(
                    session,
                    intake.Submission(
                        lat=lat,
                        lon=lon,
                        flooding=True,
                        device_token=device,
                        observed_at=REPORTED_AT - timedelta(minutes=ago),
                        water_level_cm=level,
                        text="TEST report from the end-to-end run",
                        language="mr",
                        photo=photo if with_photo else None,
                        is_test=True,
                    ),
                    now=REPORTED_AT,
                )
                if row.ward_id != WARD:
                    raise RuntimeError(f"report at {lat}, {lon} fell in {row.ward_id}, not {WARD}")
                rows.append(row.id)
            intake.rescore(session)
        with SessionLocal() as session:
            stored = session.scalars(
                select(CitizenReportRow).where(CitizenReportRow.id.in_(rows))
            ).all()
            from PIL import Image

            tags = [len(Image.open(photos.FOLDER / r.photo).getexif()) for r in stored if r.photo]
            result["reports"] = {
                "ids": rows,
                "scores": {r.id: round(r.score, 2) for r in stored},
                "photo_metadata_tags_left": tags,
            }
        s["done"].append(
            f"{len(rows)} reports in {WARD}, scores "
            f"{', '.join(f'{v:.2f}' for v in result['reports']['scores'].values())}; "
            f"photo metadata tags left: {tags}"
        )

    # 6. Operator validates --------------------------------------------------------------------
    with steps.step("operator validates", REPORTED_AT + timedelta(minutes=30), "Stage 19") as s:
        with SessionLocal() as session:
            operators.login(session, OPERATOR, password, authenticator.code())
            for report_id in rows:
                review.decide_as(session, report_id, OPERATOR, True, "matches the alert and news")
            session.commit()
        s["done"].append(f"{len(rows)} reports validated by {OPERATOR} (password and code)")

    # 7. Model update, in the sandbox ----------------------------------------------------------
    from feedback import cycle
    from models import flood, registry

    with sandbox(SANDBOX):
        with steps.step("feedback cycle", None, "Stage 20, sandbox") as s:
            _, meta = flood.load_final()
            base_version = registry.log(
                "flood", params=meta, command="end-to-end sandbox: the flood model in use"
            )
            c = cycle.run(include_test=True)
            (cycle.CYCLES / c.id / "report.md").write_text(cycle.report(c), encoding="utf-8")
            result["cycle"] = {
                "id": c.id,
                "new_labels": c.new_labels,
                "compare": {k: v for k, v in (c.compare or {}).items() if k != "by_ward"},
                "verdict": c.verdict,
                "reasons": c.reasons,
                "current": c.current["held_out"],
                "candidate": c.candidate["held_out"],
                "drift": {
                    k: v["psi"] for k, v in c.drift.get("inputs", {}).items()
                },  # PSI per input
            }
            s["done"].append(
                f"{c.new_labels} new label(s); rule verdict: {c.verdict} ({'; '.join(c.reasons)})"
            )
        with steps.step("model update (drill)", None, "Stages 15, 20, sandbox") as s:
            with SessionLocal() as session:
                operators.login(session, OPERATOR, password, authenticator.code())
                session.commit()
            folder = cycle.CYCLES / c.id
            for path in (flood.MODEL_PATH, flood.META_PATH):
                shutil.copy2(folder / path.name, path)
            meta = json.loads(flood.META_PATH.read_text("utf-8"))
            meta["drill"] = f"rule bypassed in the end-to-end sandbox; the rule said {c.verdict}"
            flood.META_PATH.write_text(json.dumps(meta, indent=2), encoding="utf-8")
            new_version = registry.log(
                "flood",
                params=meta,
                metrics={f"held_out_{k}": v for k, v in c.candidate["held_out"].items()},
                command="end-to-end drill promotion (rule bypassed, sandbox)",
                report=folder / "report.md",
            )
            after = risk.compute(
                DAY,
                "forecast",
                now=issued,
                rain=replay.ReplayRain(issued),
                run_id=f"{RUN_ID}-after",
                rain_source=f"forecast-lead{LEAD}d (end-to-end, updated model)",
            )
            p_after = {r.ward_id: r.probability for r in after["risks"]}
            p_before = {r.ward_id: r.probability for r in forecast["risks"]}
            changed = {w: (p_before[w], p_after[w]) for w in p_before if p_before[w] != p_after[w]}
            result["update"] = {
                "sandbox_versions": [base_version, new_version],
                "model_before": forecast["run"]["model"],
                "model_after": after["run"]["model"],
                "ward_before": p_before[WARD],
                "ward_after": p_after[WARD],
                "wards_changed": len(changed),
                "largest_change": max((abs(b - a) for a, b in changed.values()), default=0.0),
            }
            s["done"].append(
                f"sandbox flood v{base_version} -> v{new_version} by {OPERATOR}; {WARD} "
                f"p {p_before[WARD]} -> {p_after[WARD]}; {len(changed)} wards changed"
            )

    result["total_seconds"] = round(time.perf_counter() - began, 1)  # the chain only
    result["api_latency"] = api_latency(api, alert_id)
    result["steps"] = steps.rows
    result["finished"] = datetime.now(UTC)
    with SessionLocal.begin() as session:  # the operator goes; its log stays
        session.delete(session.get(operators.Operator, OPERATOR))
    (OUT / "e2e.json").write_text(
        json.dumps(result, indent=1, default=str, ensure_ascii=False), encoding="utf-8"
    )
    print(f"End-to-end run done in {result['total_seconds']} s: {OUT.relative_to(ROOT)}")
    return result


LATENCY_CALLS = 20


def api_latency(api, alert_id: str) -> dict:
    """What a citizen's phone waits for: median and slowest of LATENCY_CALLS calls to each
    public endpoint, in-process (no network), after one warm-up call."""
    lat, lon = PLACES[0][1], PLACES[0][2]
    calls = {
        "GET /v1/wards (map, 24 wards)": ("/v1/wards", {}),
        "GET /v1/risk (one place)": ("/v1/risk", {"lat": lat, "lon": lon}),
        "GET /v1/alerts": ("/v1/alerts", {}),
        "GET /v1/alerts/{id}/text (mr)": (f"/v1/alerts/{alert_id}/text", {"lang": "mr"}),
        "GET /v1/alerts/{id}/cap": (f"/v1/alerts/{alert_id}/cap", {}),
        "GET /v1/ask (Marathi risk question)": (
            "/v1/ask",
            {"q": "उद्या सायनमध्ये पाणी साचेल का?"},
        ),
    }
    out = {}
    for name, (path, params) in calls.items():
        api.get(path, params=params).raise_for_status()  # warm-up: caches, models
        times = []
        for _ in range(LATENCY_CALLS):
            t = time.perf_counter()
            api.get(path, params=params)
            times.append((time.perf_counter() - t) * 1000)
        times.sort()
        out[name] = {"median_ms": round(times[len(times) // 2], 1), "max_ms": round(times[-1], 1)}
    return out


def problems(result: dict) -> list[str]:
    """What the done-when needs: every link of the chain happened."""
    out = []
    approve, received = result.get("approve") or {}, result.get("received") or {}
    if not approve.get("alert_id"):
        out.append("no alert was approved")
    if not (approve.get("reach") or {}).get("cap_feed"):
        out.append("the alert is not in the CAP feed")
    sms = received.get("sms")
    if not sms or sms.get("language") != SMS[1]:
        out.append(f"no SMS in {SMS[1]}")
    if not any(p.get("lang") == PUSH_LANG for p in received.get("push", [])):
        out.append(f"no web push in {PUSH_LANG} received")
    if len((result.get("reports") or {}).get("ids", [])) != len(PLACES):
        out.append("citizen reports missing")
    if any((result.get("reports") or {}).get("photo_metadata_tags_left", [])):
        out.append("photo metadata kept")
    if (result.get("cycle") or {}).get("new_labels", 0) < 1:
        out.append("the reports did not become labels")
    versions = (result.get("update") or {}).get("sandbox_versions", [])
    if len(versions) != 2 or versions[1] <= versions[0]:
        out.append("no new model version in the sandbox")
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--report", type=Path, help="write a Markdown report")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    result = run()
    missing = problems(result)
    for p in missing:
        print(f"MISSING: {p}")
    if args.report:
        from scripts import e2e_report

        args.report.write_text(e2e_report.markdown(result, missing), encoding="utf-8")
        print(f"Wrote {args.report}")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())

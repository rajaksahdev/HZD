"""The demo, end to end, from a fresh clone (after `bash start.sh`).

python -m scripts.demo                  build what is missing, then check the API and map
python -m scripts.demo --serve          ... and start the map at http://localhost:8000
python -m scripts.demo --force          rebuild every step
python -m scripts.demo --skip-replay    leave out the replay step (the slowest download)

Steps, in order (each is the README command for its stage; a step whose output exists is
skipped, so an interrupted run resumes):

  static    ward terrain, drains and land cover (Stage 3)
  rain      IMD rain for every label year, Open-Meteo forecasts for the 2024-2025 seasons
  tide      harmonic tide fitted on 2023-2024 (Stage 5)
  forecast  rain bias correction learned on 2024, scored on 2025 (Stage 4)
  flood     XGBoost flood model (Stage 5)
  heat      ERA5 1991-2025, full-year forecasts 2024-2025, heat levels and correction (Stage 9)
  blend     archived forecasts 2021-2025 from six models, blend and trust levels (Stage 11),
            before today's runs so they carry trust
  today     today's data, today's flood and heat runs, and two hindcasts: flood on
            19 Aug 2025, heat on 23 Oct 2025 (Stages 6 and 9)
  replay    archived forecasts and the five replayed flood days (Stage 7)
  landslide landslide catalog, terrain for MMR and Raigad, susceptibility model (Stage 10),
            and the three-day rain levels from the catalogued landslides (Stage 15)
  impact    population, hospitals, shelter candidates, roads; vulnerability per ward, people
            near hillsides, and routes for the flood hindcast (Stages 12 and 15)
  slides    today's landslide run, the 18 Jul 2021 landslide hindcast and its routes, which
            keep off roads below hillsides (Stage 15)
  alerts    signing key, false-alarm shares per ward on the 2024-2025 replays, and the
            replayed 19 Aug 2025 runs through the alert engine as issued (Stage 13)
  official  one poll of SACHET, NDMA's official alert feed (Stage 14)
  voice     the 23 Oct 2025 heat forecast through the alert engine (orange alerts go out at
            once), and one of its alerts in English, Hindi and Marathi with picture cards and
            audio; every kind of message as samples (Stage 16; first run downloads the three
            voices, about 435 MB)
  assistant official guidance embedded into pgvector, and the assistant scored on its two
            test question sets (Stage 17; first run downloads the embedding model, 470 MB)
  delivery  delivery keys, then the voice step's heat alert to the CAP feed, two simulated SMS
            subscribers and a web push subscriber (a local stand-in for the push service),
            logged by channel (Stage 18)
  reports   four TEST citizen reports (three neighbours near Dadar, one in Colaba), photos
            stripped of metadata, stored and scored (Stage 19)
  feedback  one feedback cycle: validated reports against the flood model, drift of the 2025
            monsoon, a retrained candidate and the promotion rule's decision (Stage 20)
  relay     the offline phone-to-phone relay: a small coverage sweep with graphs, and the
            attack test with fake, old and repeated packets (Stage 21)
  registry  every trained model registered as an MLflow version (Stage 15)
  check     the API answers for every ward, flood, heat and landslide runs have impact and
            routes, every model is registered, one alert speaks three languages, and the map
            is built

Reports from the demo go to data/demo/, not docs/, so a demo run never changes committed files.
Needs no accounts. Every run it saves is marked TEST: the demo never passes --live.
"""

import argparse
import subprocess
import sys
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pandas as pd

from api.config import ROOT, settings

PY = sys.executable
OUT = settings.data_dir / "demo"
MODELS = settings.processed_dir / "models"
HINDCAST_DAY = "2025-08-19"
HEAT_DAY = "2025-10-23"  # the hottest day of 2025 in ERA5
SLIDE_DAY = "2021-07-18"  # Chembur and Vikhroli landslides (news); outside the catalogue
HEAT_DATA = (date(2024, 1, 31), date(2025, 12, 31))  # forecasts: ECMWF archive from Feb 2024
HEAT_SPLIT = (
    ("--train", "2024-02-01", "2024-07-31"),
    ("--validate", "2024-08-01", "2024-12-31"),
    ("--test", "2025-01-01", "2025-12-31"),
)
FORECAST_SEASONS = (2024, 2025)  # Stage 4: train on 2024, test on 2025
BLEND_YEARS = (2021, 2025)  # Stage 11: the forecast archive has two or more models from 2021
RETRY_WAIT = 60  # seconds before retrying a failed step
REPLAY_MONTHS = (("2024-05", "2024-10"), ("2025-05", "2025-10"))


def label_years() -> list[int]:
    table = pd.read_csv(ROOT / "labels" / "flood_events.csv", usecols=["date"])
    return sorted(pd.to_datetime(table["date"]).dt.year.unique().tolist())


def processed(source: str, day: date) -> Path:
    return settings.processed_dir / source / f"{day:%Y}" / f"{day:%m}" / f"{day:%d}.nc"


def run(*args: str) -> None:
    command = [PY, "-m", *args]
    print("  $ python -m " + " ".join(args), flush=True)
    subprocess.run(command, cwd=ROOT, check=True)


# --- Steps: (name, done?, do) ---------------------------------------------------------------


def static_done() -> bool:
    return (settings.processed_dir / "static" / "ward_features.csv").exists()


def static() -> None:
    run("pipelines.static")


def rain_jobs() -> list[tuple[list[str], Path]]:
    """(pipelines.run arguments, a file that exists once the job is done)."""
    blend_years = range(BLEND_YEARS[0], BLEND_YEARS[1] + 1)
    years = sorted(set(label_years()) | set(FORECAST_SEASONS) | set(blend_years))
    jobs = []
    for year in years:
        start, end = date(year, 5, 15), date(year, 10, 5)
        args = ["--start", start.isoformat(), "--end", end.isoformat(), "--sources", "imd"]
        jobs.append((args, processed("imd", end)))
    for year in FORECAST_SEASONS:
        start, end = date(year, 5, 30), date(year, 10, 1)
        args = ["--start", start.isoformat(), "--end", end.isoformat(), "--sources", "openmeteo"]
        jobs.append((args, processed("openmeteo", end)))
    return jobs


def rain_done() -> bool:
    return all(path.exists() for _, path in rain_jobs())


def rain(force: bool = False) -> None:
    for args, path in rain_jobs():
        if force or not path.exists():
            run("pipelines.run", *args)


def tide_done() -> bool:
    return (MODELS / "tide_harmonics.json").exists()


def tide() -> None:
    run("models.tide", "--fit", "2023-01-01", "2024-12-31", "--check", "2025-01-01", "2025-10-31")


def forecast_done() -> bool:
    return (MODELS / "rain_quantile_map.json").exists()


def forecast() -> None:
    run(
        "models.forecast",
        *("--train", f"{FORECAST_SEASONS[0]}-06-01", f"{FORECAST_SEASONS[0]}-09-30"),
        *("--test", f"{FORECAST_SEASONS[1]}-06-01", f"{FORECAST_SEASONS[1]}-09-30"),
        *("--report", (OUT / "forecast_skill.md").as_posix()),
    )


def flood_done() -> bool:
    return (MODELS / "flood_xgb.json").exists() and (MODELS / "flood_xgb_meta.json").exists()


def flood() -> None:
    run("models.flood", "--test-from", "2024", "--report", (OUT / "flood_model.md").as_posix())


def heat_done() -> bool:
    return (MODELS / "heat.json").exists()


def heat() -> None:
    first, last = (d.isoformat() for d in HEAT_DATA)
    run("pipelines.run", "--start", first, "--end", last, "--sources", "openmeteo")
    run("models.heat", "--fetch", "1991", "2025")
    split = [part for period in HEAT_SPLIT for part in period]
    run("models.heat", *split, "--report", (OUT / "heat.md").as_posix())


def today() -> None:  # always runs: today changes every day
    run("pipelines.run", "--days-back", "4", "--days-ahead", "1", "--sources", "imd,openmeteo")
    run("models.risk", "--date", "today", "--rain", "forecast")
    run("models.risk", "--date", HINDCAST_DAY, "--rain", "observed")
    run("models.heat", "--date", "today")
    run("models.heat", "--date", HEAT_DAY, "--source", "era5")


def landslide_done() -> bool:
    return (MODELS / "landslide_xgb.json").exists() and (MODELS / "landslide_trigger.json").exists()


def landslide() -> None:
    run("models.landslide", "--fetch")
    run("models.landslide", "--report", (OUT / "landslide.md").as_posix())
    run("models.landslide_risk", "--fetch")
    run("models.landslide_risk", "--thresholds", "--report", (OUT / "landslide_risk.md").as_posix())


def slide_hindcast() -> str | None:
    from models import risk

    prefix = f"landslide-observed-{SLIDE_DAY.replace('-', '')}"
    found = [r["run_id"] for r in risk.list_runs() if r["run_id"].startswith(prefix)]
    return found[0] if found else None


def slides() -> None:  # always runs: today changes every day
    run("models.landslide_risk", "--date", "today")
    if slide_hindcast() is None:  # its routes are computed with it (red wards)
        run("models.landslide_risk", "--date", SLIDE_DAY, "--rain", "observed")


def impact_done() -> bool:
    path = settings.processed_dir / "impact" / "ward_vulnerability.csv"
    # Stage 15 added people near hillsides: a table built before that is rebuilt
    return path.exists() and "hillside_pop" in path.read_text(encoding="utf-8").splitlines()[0]


def impact() -> None:
    from models import impact as stage12
    from models import risk

    run("models.impact", "--fetch")
    run("models.impact", "--build", "--report", (OUT / "impact.md").as_posix())
    hindcast = f"flood-observed-{HINDCAST_DAY.replace('-', '')}"
    runs = [r["run_id"] for r in risk.list_runs() if r["run_id"].startswith(hindcast)]
    replays = [r["run_id"] for r in risk.list_runs() if r["run_id"] == "replay-20250819-lead3d"]
    if runs[:1] + replays and stage12.inputs_ready():
        run("models.impact", "--routes", *(runs[:1] + replays))


ALERT_RUNS = [f"replay-20250819-lead{n}d" for n in (3, 2, 1, 0)]  # in the order they were issued


def alerts_done() -> bool:
    from alerts import keys

    return keys.key_path().exists() and (OUT / "alerts.md").exists()


def alerts() -> None:
    from alerts import keys
    from models import risk

    if not keys.key_path().exists():
        run("alerts.keys", "--new")
    run("alerts.engine", "--targets", "--report", (OUT / "alerts.md").as_posix())
    have = {r["run_id"] for r in risk.list_runs()}
    for run_id in ALERT_RUNS:
        if run_id in have:  # red drafts wait for an operator; nobody approves them here
            run("alerts.engine", "--run", run_id, "--as-issued")


def official() -> None:
    run("pipelines.sources.sachet")


def heat_forecast_run() -> str | None:
    """The day-ahead heat forecast for HEAT_DAY: orange wards, so its alerts go out at once."""
    from models import risk

    prefix = f"heat-forecast-{HEAT_DAY.replace('-', '')}-"
    found = sorted(r["run_id"] for r in risk.list_runs() if r["run_id"].startswith(prefix))
    return found[-1] if found else None


def sent_heat_alert() -> tuple[str, int] | None:
    from sqlalchemy import text

    from api.db import engine

    run_id = heat_forecast_run()
    if run_id is None:
        return None
    with engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT alert_id, sequence FROM alert_messages WHERE run_id = :r "
                "AND status = 'issued' ORDER BY ward_id, sequence DESC LIMIT 1"
            ),
            {"r": run_id},
        ).first()
    return (row.alert_id, row.sequence) if row else None


def voice() -> None:
    """Stage 16: one real alert in English, Hindi and Marathi, with picture cards and audio."""
    if heat_forecast_run() is None:
        run("models.heat", "--date", HEAT_DAY)
    # A hindcast is computed today; act as on the evening before, when a day-ahead alert goes out.
    the_eve = f"{(date.fromisoformat(HEAT_DAY) - timedelta(days=1)).isoformat()}T18:00+05:30"
    run("alerts.engine", "--run", heat_forecast_run(), "--hazard", "heat", "--at", the_eve)
    run("alerts.render", "--samples", "--out", (OUT / "voice" / "samples").as_posix())
    sent = sent_heat_alert()
    if sent is None:  # reported by the check
        print(f"  the {HEAT_DAY} heat forecast sent no alert")
        return
    run("alerts.render", "--alert", sent[0], "--out", (OUT / "voice").as_posix(), "--audio")


def models_registered() -> None:  # cheap: logs only files that differ from the current version
    run("models.registry", "--sync", "--list")


def blend_done() -> bool:
    return (MODELS / "blend.json").exists()


def blend() -> None:  # months already downloaded are skipped by --fetch itself
    run("models.blend", "--fetch", *(str(y) for y in BLEND_YEARS))
    run("models.blend", "--report", (OUT / "blend.md").as_posix())


def replay() -> None:  # months already downloaded are skipped by --fetch itself
    for first, last in REPLAY_MONTHS:
        run("models.replay", "--fetch", first, last)
    run("models.replay", "--report", (OUT / "replay.md").as_posix())


def check() -> list[str]:
    """Ask the API what the map would ask. Returns the problems found (empty when all is well)."""
    import warnings

    warnings.filterwarnings("ignore", message=".*httpx.*")  # starlette's test-client notice
    from fastapi.testclient import TestClient

    from api import main

    problems = []
    client = TestClient(main.app)
    if client.get("/v1/health").json().get("status") != "ok":
        return ["/v1/health: database not reachable"]
    body = client.get("/v1/wards").json()
    wards = [f["properties"] for f in body["features"]]
    coloured = [w for w in wards if "severity" in w]
    run_id = (body.get("run") or {}).get("run_id")
    print(f"  map run: {run_id}, {len(coloured)} of {len(wards)} wards coloured")
    if len(wards) != 24:
        problems.append(f"/v1/wards returned {len(wards)} wards, expected 24")
    if len(coloured) != 24:
        problems.append(f"the current run colours {len(coloured)} wards, expected 24")
    for warning in body.get("warnings", []):
        print(f"  warning shown: {warning}")
    point = client.get("/v1/risk", params={"lat": 19.0178, "lon": 72.8426})
    if point.status_code != 200 or point.json()["ward_id"] != "G-N":
        problems.append(f"/v1/risk for Dadar did not return ward G-N ({point.status_code})")
    runs = {r["run_id"] for r in client.get("/v1/runs", params={"limit": 200}).json()}
    hindcast = f"flood-observed-{HINDCAST_DAY.replace('-', '')}"
    if not any(r.startswith(hindcast) for r in runs):
        problems.append(f"no hindcast run for {HINDCAST_DAY}")
    heat = client.get("/v1/wards", params={"hazard": "heat"}).json()
    hot = [f["properties"] for f in heat["features"] if f["properties"].get("value") is not None]
    print(f"  heat run: {(heat.get('run') or {}).get('run_id')}, {len(hot)} wards with a value")
    if len(hot) != 24:
        problems.append(f"the current heat run has a value for {len(hot)} wards, expected 24")
    people = client.get("/v1/impact").json()
    with_people = [w for w in people.get("wards", []) if w.get("population")]
    with_shelter = [w for w in with_people if (w.get("shelter") or {}).get("facility_name")]
    print(f"  impact: {len(with_people)} wards with population, {len(with_shelter)} with a shelter")
    if len(with_people) != 24 or len(with_shelter) != 24:
        problems.append("Stage 12: expected population and a nearest shelter for all 24 wards")
    problems += check_alerts(client)
    theirs = client.get("/v1/official-alerts").json()
    print(
        f"  official: feed checked {theirs.get('last_fetch')}, {len(theirs.get('alerts', []))} "
        f"in force for the wards, {len(theirs.get('recent', []))} recent in Maharashtra"
    )
    if not theirs.get("last_fetch"):
        problems.append("Stage 14: the official SACHET feed was never fetched")
    problems += check_heat_and_landslide(client)
    problems += check_registry()
    problems += check_voice(client)
    problems += check_assistant(client)
    problems += check_delivery(client)
    problems += check_reports(client)
    problems += check_feedback()
    problems += check_relay()
    problems += check_console()
    problems += check_e2e()
    problems += check_e2e2()
    if not (ROOT / "web" / "dist" / "index.html").exists():
        problems.append("map not built: cd web && npm ci && npm run build")
    elif client.get("/").status_code != 200:
        problems.append("the API does not serve the built map at /")
    return problems


def check_heat_and_landslide(client) -> list[str]:
    """Stage 15: heat and landslide risk with impact and routes, as for floods."""
    problems = []
    heat = client.get("/v1/impact", params={"hazard": "heat"}).json()
    hot = [w for w in heat.get("wards", []) if w.get("people_at_risk") is not None]
    routed = [w for w in hot if (w.get("hospital") or {}).get("facility_name")]
    print(
        f"  heat impact: {len(hot)} wards with people at risk, {len(routed)} with a hospital "
        f"route ({heat.get('routes_run_id')})"
    )
    if len(hot) != 24 or len(routed) != 24:
        problems.append("Stage 15: heat run without people at risk or routes for all 24 wards")
    today = client.get("/v1/wards", params={"hazard": "landslide"}).json()
    rated = [f["properties"] for f in today["features"] if f["properties"].get("value") is not None]
    print(f"  landslide run: {(today.get('run') or {}).get('run_id')}, {len(rated)} wards rated")
    if len(rated) != 24:
        problems.append(f"the current landslide run rates {len(rated)} wards, expected 24")
    hindcast = slide_hindcast()
    if hindcast is None:
        return problems + [f"Stage 15: no landslide hindcast for {SLIDE_DAY}"]
    slide = client.get("/v1/impact", params={"run_id": hindcast}).json()
    levels = pd.Series([w["severity"] for w in slide["wards"]]).value_counts().to_dict()
    near = sum(w.get("exposed") or 0 for w in slide["wards"])
    at_risk = sum(w.get("people_at_risk") or 0 for w in slide["wards"])
    print(
        f"  landslide {SLIDE_DAY}: {levels}; {near:,} people near hillsides, {at_risk:,} at "
        f"risk; routes from {slide.get('routes_run_id')}"
    )
    if slide.get("routes_run_id") != hindcast:
        problems.append(f"Stage 15: the {SLIDE_DAY} landslide routes do not avoid hillside roads")
    if not near:
        problems.append("Stage 15: no people near hillsides (rebuild: python -m models.impact)")
    return problems


def check_registry() -> list[str]:
    """Stage 15: every model on disk is the current MLflow version of its name."""
    from models import registry

    labels = {name: registry.label(name) for name in registry.MODELS}
    print("  models: " + ", ".join(labels.values()))
    loose = [n for n, label in labels.items() if label.endswith("(unregistered)")]
    return [f"Stage 15: not registered in MLflow: {', '.join(loose)}"] if loose else []


DEMO_PHONES = [("+919000000201", "mr"), ("+919000000202", "en")]  # simulated gateway only


def delivery() -> None:
    """Stage 18: the 23 Oct 2025 heat alert to the CAP feed, two simulated SMS subscribers and
    a web push subscriber, as on the evening it went out. Web push goes to the local stand-in
    for a browser's push service (delivery/testpush.py), through real encryption and VAPID."""
    import os
    import warnings

    from dotenv import load_dotenv
    from fastapi.testclient import TestClient
    from sqlalchemy import text

    from api import main
    from api.db import SessionLocal, engine
    from delivery import subscribers as subs
    from delivery.send import Service
    from delivery.testpush import Receiver

    run("delivery.keys", "--new")
    load_dotenv(ROOT / ".env")  # the keys step may have added CONTACT_PEPPER
    sent = sent_heat_alert()
    if sent is None:
        print("  no heat alert to deliver (the voice step sends one)")
        return
    alert_id = sent[0]
    with engine.connect() as conn:
        ward = conn.execute(
            text("SELECT ward_id FROM alert_messages WHERE alert_id = :a LIMIT 1"), {"a": alert_id}
        ).scalar()
    os.environ["DELIVERY_ALLOW_LOCAL_PUSH"] = "1"
    warnings.filterwarnings("ignore", message=".*httpx.*")
    client = TestClient(main.app)
    with SessionLocal.begin() as session:
        for number, lang in DEMO_PHONES:
            subs.subscribe(session, "sms", {"number": number}, [ward], lang, consent=True)
    with Receiver() as receiver:
        sub = receiver.subscription()
        resp = client.post(
            "/v1/push/subscribe",
            json={"subscription": sub, "wards": [ward], "lang": "hi", "consent": True},
        )
        resp.raise_for_status()
        the_eve = datetime.fromisoformat(
            f"{date.fromisoformat(HEAT_DAY) - timedelta(days=1)}T19:00+05:30"
        )
        counts = Service().run(the_eve, alert_id)
        got = receiver.messages()
        client.post("/v1/push/unsubscribe", json={"endpoint": sub["endpoint"]})
    for (channel, status), n in sorted(counts.items()):
        print(f"  {channel:8} {status:8} {n}")
    for m in got:
        print(
            f"  push received and decrypted: {m['payload']['title']} (VAPID signed: {m['vapid']})"
        )
    os.environ.pop("DELIVERY_ALLOW_LOCAL_PUSH", None)


DEMO_REPORTS = [  # (device, lat, lon, flooding, water level cm, photo)
    ("demo-device-dadar-0001", 19.0178, 72.8426, True, 45, True),
    ("demo-device-dadar-0002", 19.0185, 72.8431, True, 30, True),
    ("demo-device-dadar-0003", 19.0171, 72.8420, True, None, False),
    ("demo-device-colaba-0004", 18.9067, 72.8147, False, None, False),
]


def _demo_photo() -> bytes:
    """A street-sized photo carrying GPS position and camera name, as a phone would send."""
    import io

    from PIL import Image

    image = Image.new("RGB", (2400, 1800), (60, 100, 150))
    exif = Image.Exif()
    exif[0x010F] = "DemoPhone"
    exif[0x8825] = {1: "N", 2: (19.0, 1.0, 4.0), 3: "E", 4: (72.0, 50.0, 33.0)}
    out = io.BytesIO()
    image.save(out, "JPEG", exif=exif)
    return out.getvalue()


def reports() -> None:
    """Stage 19: four TEST citizen reports (three neighbours near Dadar report flooding, one
    in Colaba none), stored, stripped of photo metadata and scored; then scored again so the
    neighbours' agreement counts. Earlier demo reports are replaced."""
    from dotenv import load_dotenv
    from sqlalchemy import delete

    from api.db import CitizenReportRow, SessionLocal, init_db
    from reports import intake

    load_dotenv(ROOT / ".env")  # CONTACT_PEPPER, made by the delivery step
    init_db()
    devices = [intake.device_hash(d) for d, *_ in DEMO_REPORTS]
    photo = _demo_photo()
    with SessionLocal.begin() as session:
        session.execute(
            delete(CitizenReportRow).where(
                CitizenReportRow.is_test.is_(True), CitizenReportRow.device.in_(devices)
            )
        )
        for device, lat, lon, flooding, level, with_photo in DEMO_REPORTS:
            row = intake.submit(
                session,
                intake.Submission(
                    lat=lat,
                    lon=lon,
                    flooding=flooding,
                    device_token=device,
                    water_level_cm=level,
                    photo=photo if with_photo else None,
                    text="TEST report from the demo",
                    is_test=True,
                ),
            )
            what = f"flooding {level or '?'} cm" if flooding else "no flooding"
            print(f"  report {row.id}: ward {row.ward_id}, {what}, score {row.score:.2f}")
        intake.rescore(session)


def check_reports(client) -> list[str]:
    """Stage 19: the demo reports are stored and scored, listed without private details, the
    photos carry no metadata, and neighbours' agreement raised the scores."""
    import io
    import json

    from PIL import Image
    from sqlalchemy import select

    from api.db import CitizenReportRow, SessionLocal
    from reports import intake, photos

    devices = [intake.device_hash(d) for d, *_ in DEMO_REPORTS]
    with SessionLocal() as session:
        rows = session.scalars(
            select(CitizenReportRow).where(CitizenReportRow.device.in_(devices))
        ).all()
    problems = []
    if len(rows) != len(DEMO_REPORTS):
        return [f"Stage 19: {len(rows)} demo reports stored, expected {len(DEMO_REPORTS)}"]
    listed = {f["properties"]["report_id"]: f for f in client.get("/v1/reports").json()["features"]}
    missing = [r.id for r in rows if r.id not in listed]
    if missing:
        problems.append(f"Stage 19: reports not listed: {missing}")
    leaked = [
        k for f in listed.values() for k in ("text", "note", "device") if k in f["properties"]
    ]
    if leaked:
        problems.append(f"Stage 19: the public list shows {sorted(set(leaked))}")
    tagged = [
        r.photo
        for r in rows
        if r.photo and len(Image.open(io.BytesIO((photos.FOLDER / r.photo).read_bytes())).getexif())
    ]
    if tagged:
        problems.append(f"Stage 19: photo metadata kept in {tagged}")
    agreeing = [json.loads(r.score_parts)["nearby"]["value"] for r in rows if r.flooding]
    if not agreeing or min(agreeing) <= 0.5:
        problems.append("Stage 19: neighbouring reports did not raise each other's score")
    scores = ", ".join(f"{r.ward_id} {r.score:.2f}" for r in rows)
    print(f"  reports: {len(rows)} stored and scored ({scores}); photos without metadata")
    return problems


def feedback() -> None:
    """Stage 20: one feedback cycle (compare, drift, retrain, decide), report in data/demo."""
    run("feedback.cycle", "--run", "--report", (OUT / "feedback.md").as_posix())


def check_feedback() -> list[str]:
    """Stage 20: the cycle wrote its record, measured drift, kept a candidate and decided."""
    import json

    from feedback import cycle

    runs = sorted(cycle.CYCLES.glob("*/cycle.json"))
    if not runs or not (OUT / "feedback.md").exists():
        return ["Stage 20: no feedback cycle recorded"]
    last = json.loads(runs[-1].read_text("utf-8"))
    problems = []
    if "inputs" not in last["drift"]:
        problems.append(f"Stage 20: drift not measured ({last['drift'].get('note')})")
    if not (runs[-1].parent / "flood_xgb.json").exists():
        problems.append("Stage 20: the cycle kept no candidate model")
    if last["verdict"] not in ("no change", "keep current", "promote"):
        problems.append(f"Stage 20: no decision in cycle {last['id']}")
    flagged = last["drift"].get("flagged_by_season", {}).get(str(cycle.RECENT), {})
    print(
        f"  feedback: cycle {last['id']}: {last['verdict']}; {last['new_labels']} new labels; "
        f"{flagged.get('flagged_share', 0):.0%} of {cycle.RECENT} ward-days flagged"
    )
    return problems


def relay() -> None:
    """Stage 21: a small coverage sweep with its graphs, and the attack test."""
    folder = OUT / "relay"
    run(
        "relay.coverage",
        "--quick",
        "--figures",
        folder.as_posix(),
        "--report",
        (folder / "coverage.md").as_posix(),
    )
    run("relay.attack", "--report", (folder / "attack.md").as_posix())


def check_relay() -> list[str]:
    """Stage 21: coverage graphs drawn and zero fake packets accepted."""
    import json

    folder = OUT / "relay"
    problems = []
    graphs = sorted(folder.glob("coverage_by_*.png"))
    if len(graphs) < 3:
        problems.append(f"Stage 21: {len(graphs)} coverage graphs drawn, expected 3")
    result = folder / "attack.json"
    if not result.exists():
        return problems + ["Stage 21: the attack test did not run"]
    r = json.loads(result.read_text("utf-8"))
    print(
        f"  relay: {len(graphs)} coverage graphs; attack: {r['fakes_accepted']} fake and "
        f"{r['wrong_accepts']} stale packets accepted, update reached {r['update_coverage']:.0%}"
    )
    if r["fakes_accepted"] or r["wrong_accepts"]:
        problems.append("Stage 21: a phone accepted a fake, old or repeated packet")
    return problems


DRILL_RUN = "replay-20250819-lead0d"  # issued 00:00 IST on 19 Aug 2025; red drafts wait
DRILL_AT = "2025-08-19T07:00+05:30"  # the operator's shift that morning
DRILL_WARD = "K-W"
DRILL_PHONE = ("+919000000203", "mr")  # simulated gateway only
DRILL_OPERATOR = "demo-operator"


def console() -> None:
    """Stage 22: a drill on the operator console as on the morning of 19 Aug 2025. A TEST
    operator logs in with password and authenticator code, approves the red flood draft for
    one ward, sees its reach (CAP feed and a simulated SMS subscriber), and cancels it as a
    false alarm. The demo operator is removed afterwards; earlier drills are replaced."""
    import json
    import secrets as pysecrets
    import warnings

    from dotenv import load_dotenv
    from fastapi.testclient import TestClient
    from sqlalchemy import text

    from alerts import operators
    from api.db import SessionLocal, engine
    from console.app import HEADER, Clock, create_app
    from delivery import subscribers as subs

    load_dotenv(ROOT / ".env")
    warnings.filterwarnings("ignore", message=".*httpx.*")
    with engine.begin() as conn:  # the last drill: what its operator sent, and the deliveries
        old = (
            conn.execute(
                text("SELECT DISTINCT alert_id FROM alert_messages WHERE approved_by = :o"),
                {"o": DRILL_OPERATOR},
            )
            .scalars()
            .all()
        )
        conn.execute(text("DELETE FROM deliveries WHERE alert_id = ANY(:a)"), {"a": old})
        conn.execute(
            text("DELETE FROM alert_messages WHERE approved_by = :o"), {"o": DRILL_OPERATOR}
        )
        conn.execute(text("DELETE FROM operators WHERE name = :o"), {"o": DRILL_OPERATOR})
        have_run = conn.execute(
            text("SELECT count(*) FROM risk_runs WHERE run_id = :r"), {"r": DRILL_RUN}
        ).scalar()
        waiting = conn.execute(
            text(
                "SELECT count(*) FROM alert_messages WHERE run_id = :r AND ward_id = :w "
                "AND status = 'pending'"
            ),
            {"r": DRILL_RUN, "w": DRILL_WARD},
        ).scalar()
    if not have_run:
        print(f"  no {DRILL_RUN} run (the replay step makes it); no drill")
        return
    if not waiting:  # the engine makes the drafts again, as when the run came in
        run("alerts.engine", "--run", DRILL_RUN, "--as-issued")

    password = pysecrets.token_urlsafe(18)  # never shown; the operator is removed at the end
    with SessionLocal.begin() as session:
        secret = operators.add(session, DRILL_OPERATOR, password)
        number, lang = DRILL_PHONE
        subs.subscribe(session, "sms", {"number": number}, [DRILL_WARD], lang, consent=True)

    client = TestClient(
        create_app(Clock(datetime.fromisoformat(DRILL_AT))), base_url="http://127.0.0.1"
    )
    h = {HEADER: "1"}
    step = operators.step_of(datetime.now(UTC))
    login = {"name": DRILL_OPERATOR, "password": password, "code": operators.code_at(secret, step)}
    client.post("/api/login", json=login, headers=h).raise_for_status()
    began = time.monotonic()
    view = client.get("/api/overview").json()
    draft = next(
        (w for w in view["waiting"] if w["ward_id"] == DRILL_WARD and w["severity"] == "red"),
        None,
    )
    out = {"at": DRILL_AT, "waiting": len(view["waiting"]), "ward": DRILL_WARD}
    print(f"  {len(view['waiting'])} drafts waiting at {DRILL_AT}; {len(view['active'])} active")
    if draft is not None:
        sent = client.post("/api/approve", json={"message_ids": [draft["id"]]}, headers=h).json()
        result = out["approved"] = sent["results"][0]
        print(f"  approved {result.get('alert_id')}: {result}; delivery {sent['delivery']}")
    if draft is not None and result["ok"]:
        view = client.get("/api/overview").json()
        r = out["reach"] = next(a for a in view["active"] if a["alert_id"] == result["alert_id"])[
            "reach"
        ]
        print(
            f"  reach: {r['reached']} of {r['subscribers']} subscribers, CAP feed "
            f"{'yes' if r['cap_feed'] else 'no'}, ward population {r['population']}"
        )
        resp = client.post(
            "/api/cancel",
            json={"alert_id": result["alert_id"], "reason": "False alarm: drill"},
            headers=h,
        )
        out["cancel"] = resp.json() if resp.status_code == 200 else {"error": resp.text}
        view = client.get("/api/overview").json()
        ended = [x for x in view["false_alarms"]["recent"] if x["alert_id"] == result["alert_id"]]
        out["outcome"] = ended[0]["outcome"] if ended else None
        out["seconds"] = round(time.monotonic() - began, 1)
        print(f"  cancelled: {out['cancel']}; outcome: {out['outcome']}")
        print(f"  login to cancel, delivery included: {out['seconds']} s")
    client.post("/api/logout", headers=h)
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM operators WHERE name = :o"), {"o": DRILL_OPERATOR})
    (OUT / "console.json").write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")


def check_console() -> list[str]:
    """Stage 22: the operator approved, saw reach and cancelled; both messages are signed."""
    import json

    from sqlalchemy import text

    from alerts import keys
    from alerts.engine import messages
    from api.db import engine

    path = OUT / "console.json"
    if not path.exists():
        return ["Stage 22: the console drill did not run"]
    out = json.loads(path.read_text("utf-8"))
    approved, reach = out.get("approved") or {}, out.get("reach") or {}
    if not approved.get("ok"):
        return [f"Stage 22: the operator could not approve: {approved or 'no draft'}"]
    problems = []
    if not reach.get("cap_feed") or not reach.get("reached"):
        problems.append(f"Stage 22: the approved alert reached nobody: {reach}")
    if "sequence" not in (out.get("cancel") or {}):
        problems.append(f"Stage 22: the cancel failed: {out.get('cancel')}")
    with engine.connect() as conn:
        history = messages(conn, approved["alert_id"])
        public = dict(conn.execute(text("SELECT key_id, public_key FROM alert_keys")).all())
    kinds = [m.message_type.value for m in history]
    if kinds != ["alert", "cancel"]:
        problems.append(f"Stage 22: drill messages are {kinds}, expected alert then cancel")
    if not all(keys.verify(public.get(m.key_id, ""), m.model_dump(mode="json")) for m in history):
        problems.append("Stage 22: a drill message has a bad signature")
    print(
        f"  console: approved {approved['alert_id']}, reach {reach.get('reached')} of "
        f"{reach.get('subscribers')} subscribers + CAP feed, cancelled; "
        f"outcome {out.get('outcome')}"
    )
    return problems


def e2e() -> None:
    """Stage 23: forecast to local-language alert to citizen report to model update, in one
    run (a TEST hindcast of 19 Aug 2025; the model update in a sandbox)."""
    run("scripts.e2e", "--report", (OUT / "e2e.md").as_posix())


def check_e2e() -> list[str]:
    """Stage 23: every link of the chain happened in the last end-to-end run."""
    import json

    from scripts import e2e as end_to_end

    path = settings.data_dir / "e2e" / "e2e.json"
    if not path.exists():
        return ["Stage 23: the end-to-end run did not run"]
    r = json.loads(path.read_text("utf-8"))
    print(
        f"  e2e: {r['approve']['alert_id']} to {r['received']['sms']['language']} SMS and "
        f"{r['received']['push'][0]['lang']} push, {len(r['reports']['ids'])} reports, rule "
        f"'{r['cycle']['verdict']}', sandbox v{r['update']['sandbox_versions'][-1]}; "
        f"{r['total_seconds']} s"
    )
    return [f"Stage 23: {p}" for p in end_to_end.problems(r)]


def e2e2_inputs() -> list[str]:
    """What the second plan's run needs that this demo does not build (Stages 26-39)."""
    from models import flood_v2, map_pack, route_pack, upstream

    need = []
    if not list(route_pack.OUT_DIR.glob("mumbai_*.json.gz")):
        need.append("a Mumbai route pack (python -m models.route_pack --pack mumbai)")
    if not list(map_pack.OUT_DIR.glob("mumbai_*.json.gz")):
        need.append("a Mumbai street map (python -m models.map_pack --pack mumbai)")
    if not flood_v2.MODEL_PATH.exists():
        need.append("flood v2 (python -m models.flood_v2 --train)")
    if not upstream.lakes_path("sikkim").exists():
        need.append("Sikkim lakes (python -m models.upstream --pack sikkim --lakes)")
    return need


def e2e2() -> None:
    """Stage 43: the second plan's chain, cell risk to a phone's call for help, in one run.
    Skipped while its inputs are missing: they come from the long second-plan builds."""
    need = e2e2_inputs()
    if need:
        print("  e2e2 skipped; it needs " + "; ".join(need))
        return
    run("scripts.e2e2", "--report", (OUT / "e2e2.md").as_posix())


def check_e2e2() -> list[str]:
    """Stage 43: every link of the second plan's chain happened, when it could run."""
    import json

    from scripts import e2e2 as second

    path = settings.data_dir / "e2e2" / "e2e2.json"
    if e2e2_inputs() or not path.exists():
        return []  # not built here: nothing to check
    r = json.loads(path.read_text("utf-8"))
    print(
        f"  e2e2: {r['drill']['alert_id']}, phone {r['phones']['in F-N']['action']}, fallback "
        f"{r['fallback']['at_3m05s']} text, reply {r['reply']['verdict']}; {r['total_seconds']} s"
    )
    return [f"Stage 43: {p}" for p in second.problems(r)]


def check_delivery(client) -> list[str]:
    """Stage 18: one alert reached three channels, and every delivery is in the log."""
    sent = sent_heat_alert()
    if sent is None:
        return ["Stage 18: no heat alert to check deliveries for"]
    log = client.get("/v1/deliveries", params={"alert_id": sent[0]}).json()
    reached = sorted(c for c, by in log["by_channel"].items() if by.get("sent"))
    print(
        f"  delivery: {sent[0]} sent on {', '.join(reached) or 'no channel'}: {log['by_channel']}"
    )
    feed = client.get("/v1/feed/cap.atom")
    problems = []
    if len(reached) < 3:
        problems.append(f"Stage 18: the alert reached {len(reached)} channels, expected 3")
    if feed.status_code != 200 or sent[0] not in feed.text:
        problems.append("Stage 18: the CAP feed does not list the alert")
    return problems


def assistant() -> None:
    """Stage 17: official guidance into pgvector, then the assistant on its test questions."""
    run("assistant.retrieve", "--build")
    for name in ("test", "test2"):
        run("assistant.eval", "--set", name, "--report", (OUT / f"assistant_{name}.md").as_posix())


ASK_CHECKS = [
    ("Is there a flood risk in Andheri West today?", "risk", ["K-W"]),
    ("लू लगने पर क्या करें?", "advice", []),
    ("चेंबूरमध्ये जवळचे निवारा केंद्र कुठे आहे?", "shelter", ["M-W"]),
]


def check_assistant(client) -> list[str]:
    """Stage 17: one question per language through /v1/ask."""
    problems, seen = [], []
    for question, intent, wards in ASK_CHECKS:
        resp = client.get("/v1/ask", params={"q": question})
        body = resp.json() if resp.status_code == 200 else {}
        if body.get("intent") != intent or body.get("wards") != wards or not body.get("text"):
            problems.append(
                f"Stage 17: /v1/ask '{question}' gave {resp.status_code} {body.get('intent')}"
            )
        else:
            seen.append(f"{body['language']} {intent}")
    if seen:
        print(f"  assistant: answered {', '.join(seen)}; scores in data/demo/assistant_test*.md")
    return problems


def check_voice(client) -> list[str]:
    """Stage 16: one sent alert renders in three languages, with a card and audio."""
    sent = sent_heat_alert()
    if sent is None:
        return [f"Stage 16: no heat alert sent from the {HEAT_DAY} forecast"]
    alert_id, sequence = sent
    problems, said = [], []
    for lang in ("en", "hi", "mr"):
        q = {"lang": lang, "sequence": sequence}
        words = client.get(f"/v1/alerts/{alert_id}/text", params=q)
        picture = client.get(f"/v1/alerts/{alert_id}/card.svg", params=q)
        audio = client.get(f"/v1/alerts/{alert_id}/audio.wav", params=q)
        if words.status_code != 200 or picture.status_code != 200 or audio.status_code != 200:
            problems.append(
                f"Stage 16: {lang} text {words.status_code}, card {picture.status_code}, "
                f"audio {audio.status_code}"
            )
            continue
        seconds = (len(audio.content) - 44) / (2 * 16000)
        said.append(f"{lang} {seconds:.0f} s")
        if lang == "en":
            print(f"  voice: {alert_id}: {words.json()['headline']}")
    if said:
        print(f"  voice: text, picture card and audio in {', '.join(said)}; in data/demo/voice/")
    return problems


def check_alerts(client) -> list[str]:
    """Stage 13: the replayed runs produced messages, and every sent one has a valid signature."""
    from sqlalchemy import text

    from alerts import keys
    from api.db import engine

    public = {k["key_id"]: k["public_key"] for k in client.get("/v1/alert-keys").json()}
    if not public:
        return ["Stage 13: no alert signing key registered"]
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT status, alert_id FROM alert_messages WHERE run_id = ANY(:r)"),
            {"r": ALERT_RUNS},
        ).all()
    sent = sorted({a for status, a in rows if status == "issued"})
    held = sum(status == "pending" for status, _ in rows)
    print(
        f"  alerts: {len(rows)} messages for the 19 Aug 2025 replays, {len(sent)} alerts sent, "
        f"{held} waiting for an operator"
    )
    if not rows:
        with engine.connect() as conn:
            replayed = conn.execute(
                text("SELECT count(*) FROM risk_runs WHERE run_id = ANY(:r)"), {"r": ALERT_RUNS}
            ).scalar()
        return ["Stage 13: the replayed runs produced no alert messages"] if replayed else []
    bad = [
        m["alert_id"]
        for a in sent
        for m in client.get(f"/v1/alerts/{a}").json()["messages"]
        if not keys.verify(public.get(m["key_id"], ""), m)
    ]
    return [f"Stage 13: bad signature on {', '.join(bad)}"] if bad else []


STEPS = [
    ("static", static_done, static),
    ("rain", rain_done, rain),
    ("tide", tide_done, tide),
    ("forecast", forecast_done, forecast),
    ("flood", flood_done, flood),
    ("heat", heat_done, heat),
    ("blend", blend_done, blend),
    ("today", lambda: False, today),
    ("replay", lambda: False, replay),
    ("landslide", landslide_done, landslide),
    ("impact", impact_done, impact),
    ("slides", lambda: False, slides),
    ("alerts", alerts_done, alerts),
    ("official", lambda: False, official),
    ("voice", lambda: False, voice),
    ("assistant", lambda: False, assistant),
    ("delivery", lambda: False, delivery),
    ("reports", lambda: False, reports),
    ("feedback", lambda: False, feedback),
    ("relay", lambda: False, relay),
    ("console", lambda: False, console),
    ("e2e", lambda: False, e2e),
    ("e2e2", lambda: False, e2e2),
    ("registry", lambda: False, models_registered),
]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the demo end to end.")
    parser.add_argument("--force", action="store_true", help="rebuild every step")
    parser.add_argument("--skip-replay", action="store_true", help="leave out Stage 7")
    parser.add_argument("--serve", action="store_true", help="start the map when done")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args(argv)
    OUT.mkdir(parents=True, exist_ok=True)

    began = time.monotonic()
    print(f"HazardLens demo, {datetime.now(UTC):%Y-%m-%d %H:%M} UTC. All runs are TEST.")
    for number, (name, done, do) in enumerate(STEPS, start=1):
        header = f"[{number}/{len(STEPS) + 1}] {name}"
        if name == "replay" and args.skip_replay:
            print(f"{header}: skipped (--skip-replay)")
            continue
        if done() and not args.force:
            print(f"{header}: already built")
            continue
        print(f"{header}", flush=True)
        step_began = time.monotonic()
        for attempt in (1, 2):  # every step resumes, so one retry rides out a dropped download
            try:
                if name == "rain":
                    rain(force=args.force and attempt == 1)
                else:
                    do()
                break
            except subprocess.CalledProcessError:
                if attempt == 2:
                    print(f"\nDemo FAILED at step {name}. Run the demo again to resume.")
                    return 1
                print(f"  step {name} failed; retrying once in {RETRY_WAIT} s", flush=True)
                time.sleep(RETRY_WAIT)
        print(f"  done in {time.monotonic() - step_began:.0f} s")

    print(f"[{len(STEPS) + 1}/{len(STEPS) + 1}] check")
    problems = check()
    minutes = (time.monotonic() - began) / 60
    if problems:
        print("\nDemo FAILED:\n  " + "\n  ".join(problems))
        return 1
    print(f"\nDemo OK in {minutes:.1f} min. Reports in {OUT.relative_to(ROOT).as_posix()}/.")
    print(f"Map: uvicorn api.main:app --port {args.port}   then http://localhost:{args.port}")
    print(f"     a flood day: http://localhost:{args.port}/?run=replay-20250819-lead3d")
    if args.serve:
        subprocess.run(
            [PY, "-m", "uvicorn", "api.main:app", "--port", str(args.port)], cwd=ROOT, check=False
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())

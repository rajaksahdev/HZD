"""End-to-end run of the second plan (Stage 43): from cell risk to a phone's call for help, with
each step timed.

The story goes on from Stage 23's (scripts/e2e.py): 19 Aug 2025, a real Mumbai flood day, ward
F-N (Sion, Matunga). Stage 23 showed forecast -> ward alert -> SMS and push -> reports -> model
update. This run shows what Stages 24-42 added, in one go:

1. cell risk     flood v2 per res-8 cell on that day (Stages 26, 31), from IMD rain as a perfect
                 forecast, so it is an upper bound, scored against the day's labelled cells.
2. hill segment  the South Lhonak lake burst, Sikkim, 3 Oct 2023 22:13 IST (Stage 32b): the
                 upstream countdown to Chungthang, against the reported arrival at about 00:30.
                 Read only: no alert.
3. drill alert   a red TEST drill for F-N, approved by the drill operator through the real
                 approval with its own authenticator secret (Stage 40), signed (Stage 13).
4. delivery      the delivery service: CAP feed, the region's Firebase topic (to a stand-in for
                 Firebase in this run: the real phones are the phone drill, docs/drills.md),
                 subscribers by simulated SMS. Nothing goes to a real phone or number.
5. phones        two phones in the app's own way (Stages 37-38): the signed message from the
                 Firebase payload, checked with the alert key the app ships, then filtered by
                 each phone's own cell through the signed route pack: one in F-N rings, one in
                 K-W keeps quiet.
6. way out       the route pack and street map pass the phone's check (Stages 35, 39); the F-N
                 phone's walking route to a safe place and the guidance along it (Stage 39).
7. check-ins     the F-N phone confirms and asks for help (with its cell); a second phone with a
                 backup number never confirms (Stage 40).
8. SMS fallback  3 minutes after a red alert without a receipt the backup number gets a text,
                 taken by the SMS bridge as the gateway phone would take it (Stage 40).
9. SMS reply     the backup number answers "मदत हवी" (Marathi: need help); the reply is read,
                 linked to the alert and confirmed by text.
10. console      the operator console's check-ins and calls for help, numbers masked (Stage 40).
11. all clear    the drill is cancelled: the F-N phone clears, and the cancel follows by SMS
                 to the number that got the alert by SMS.

Everything is TEST. No model is trained or changed; the run checks that model files are not
touched. Numbers are from the unallocated +91 98000 test block. The run refuses to start while
the real SMS bridge listens on 127.0.0.1:8030, so no queued text can reach the gateway phone.
Each run removes the previous run's alert, phones, texts and answers first; this run's cancelled
drill alert stays for the console and the drill report (data/e2e2/).

python -m scripts.e2e2 [--report docs/e2e2.md]
"""

import argparse
import json
import secrets
import socket
import sys
import time
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path

import h3
import httpx
import numpy as np
from fastapi.testclient import TestClient
from sqlalchemy import text

from api.config import ROOT, settings
from scripts.e2e import Steps, ist

IST = timezone(timedelta(hours=5, minutes=30))
DAY = date(2025, 8, 19)
WARD, ELSEWHERE = "F-N", "K-W"
HERE = (19.0317, 72.8577)  # King's Circle, F-N (Stage 23's second report)
BACKUP = "+919800000431"  # unallocated test block: never a real person
SIKKIM_LAKE = "GL088195E27912N"  # South Lhonak (Hi-MAG), labels/upstream_starts.csv
BURST = datetime(2023, 10, 3, 22, 13, tzinfo=IST)
CHUNGTHANG = (27.6045, 88.6456)
CHUNGTHANG_REPORTED = datetime(2023, 10, 4, 0, 30, tzinfo=IST)
OUT = settings.data_dir / "e2e2"
APP_ASSETS = ROOT / "android" / "app" / "src" / "main" / "assets"
BRIDGE = ("127.0.0.1", 8030)


def bridge_running() -> bool:
    try:
        with socket.create_connection(BRIDGE, timeout=0.5):
            return True
    except OSError:
        return False


def latest_pack(folder: Path, region: str) -> Path:
    files = sorted(
        folder.glob(f"{region}_*.json.gz"), key=lambda p: int(p.stem.split("_")[-1].split(".")[0])
    )
    if not files:
        raise SystemExit(f"no pack for {region} in {folder}: build it first (CLAUDE.md)")
    return files[-1]


def app_keys(name: str) -> dict[str, str]:
    """The public keys the phone app ships (android/app/src/main/assets)."""
    return json.loads((APP_ASSETS / name).read_text(encoding="utf-8"))["keys"]


class NoPush:
    """Web push is Stage 18's story; this run does not send any."""

    name = "webpush"

    def send(self, *a, **k):
        from delivery.channels import Result

        return Result("skipped", "not part of this run")


class StandInFirebase:
    """httpx transport standing in for fcm.googleapis.com: keeps what would reach the phones."""

    def __init__(self):
        self.messages: list[dict] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.messages.append(json.loads(request.content)["message"])
        return httpx.Response(
            200, json={"name": f"projects/stand-in/messages/{len(self.messages)}"}
        )

    def channel(self):
        from delivery import channels

        client = httpx.Client(transport=httpx.MockTransport(self))
        return channels.FcmPush(
            token_source=lambda: "stand-in", client=client, project_id="stand-in"
        )


def model_files() -> dict[str, float]:
    folder = settings.processed_dir / "models"
    return {str(p.relative_to(ROOT)): p.stat().st_mtime for p in folder.rglob("*") if p.is_file()}


# --- clean-up -------------------------------------------------------------------------------


def cleanup(engine) -> None:
    """Remove the previous run's rows. Their ids are written to data/e2e2/made.json as they are
    made, so a run that stopped half way is cleaned up too."""
    path = OUT / "made.json"
    if not path.exists():
        return
    made = json.loads(path.read_text(encoding="utf-8"))
    a, d, s = made.get("alerts", []), made.get("devices", []), made.get("subscribers", [])
    with engine.begin() as conn:
        conn.execute(
            text("DELETE FROM sms_inbox WHERE alert_id = ANY(:a) OR id = ANY(:i)"),
            {"a": a, "i": made.get("inbox", [])},
        )
        conn.execute(
            text("DELETE FROM sms_outbox WHERE alert_id = ANY(:a) OR subscriber_id = ANY(:s)"),
            {"a": a, "s": s},
        )
        conn.execute(
            text(
                "DELETE FROM alert_status WHERE alert_id = ANY(:a) OR device_id = "
                "ANY(:d) OR subscriber_id = ANY(:s)"
            ),
            {"a": a, "d": d, "s": s},
        )
        conn.execute(text("DELETE FROM delivery_receipts WHERE alert_id = ANY(:a)"), {"a": a})
        conn.execute(text("DELETE FROM deliveries WHERE alert_id = ANY(:a)"), {"a": a})
        conn.execute(text("DELETE FROM alert_messages WHERE alert_id = ANY(:a)"), {"a": a})
        conn.execute(text("DELETE FROM app_devices WHERE device_id = ANY(:d)"), {"d": d})
        conn.execute(
            text("DELETE FROM subscribers WHERE id = ANY(:s) OR fallback_for = ANY(:d)"),
            {"s": s, "d": d},
        )


# --- the run --------------------------------------------------------------------------------


def run() -> dict:
    from alerts import keys as alert_keys
    from api.db import SessionLocal, init_db
    from api.db import engine as db_engine
    from delivery import channels, fallback, keys, sms_bridge
    from delivery.send import Service, due
    from drills import report as drill_report
    from drills import run as drill
    from evaluation import data, methods
    from models import map_pack, route_pack, upstream
    from relay import alarm, escape
    from relay.device import Packet, Phone

    if bridge_running():
        raise SystemExit(
            "The SMS bridge is running on 127.0.0.1:8030: stop it first, so no text "
            "of this run can reach the gateway phone."
        )
    init_db()
    cleanup(db_engine)
    with db_engine.connect() as conn:
        waiting = conn.execute(
            text("SELECT count(*) FROM sms_outbox WHERE status IN ('queued', 'claimed')")
        ).scalar()
    if waiting:
        raise SystemExit(
            f"{waiting} text(s) wait for the gateway phone: send them (bridge and "
            "gateway) or clear them first; this run takes every queued text."
        )
    OUT.mkdir(parents=True, exist_ok=True)
    before = model_files()
    steps = Steps()
    made = {"alerts": [], "devices": [], "subscribers": [], "inbox": []}

    def remember() -> None:
        (OUT / "made.json").write_text(json.dumps(made), encoding="utf-8")

    result: dict = {"story": {"day": str(DAY), "ward": WARD}, "made": made}
    began = time.perf_counter()

    # 1. Cell risk ------------------------------------------------------------------------------
    with steps.step("cell risk", datetime(2025, 8, 18, 0, 0, tzinfo=IST), "Stages 26, 30, 31") as s:
        with data.live() as conn:
            cells = data.cells(conn, "mumbai")
            imd = data.imd(conn, sorted(cells["query_cell"].dropna().unique()))
            labelled = data.event_cells(conn, "mumbai")
        grid = methods.flood_v2(cells, imd, methods.day_index([DAY]))
        lv = grid.levels(DAY, np.arange(len(cells)))
        pack = route_pack.read(latest_pack(route_pack.OUT_DIR, "mumbai"))
        ward_cells = set(pack["areas"][WARD])
        in_ward = (cells["ward_id"] == WARD).to_numpy()
        hit_cells = set(labelled[labelled["day"] == DAY]["cell_id"]) & set(cells["cell_id"])
        is_hit = cells["cell_id"].isin(hit_cells).to_numpy()
        warned = lv >= 2
        result["cell_risk"] = {
            "cells": int(len(cells)),
            "by_level": {int(k): int((lv == k).sum()) for k in range(4)},
            "orange_or_red": int(warned.sum()),
            "people_orange_or_red": int(cells["population"].to_numpy()[warned].sum()),
            "ward_cells": int(in_ward.sum()),
            "ward_orange_or_red": int((warned & in_ward).sum()),
            "labelled_cells": len(hit_cells),
            "labelled_warned": int((warned & is_hit).sum()),
            "note": "IMD rain as a perfect forecast: an upper bound on what a forecast could do",
        }
        r = result["cell_risk"]
        s["done"].append(
            f"{r['orange_or_red']} of {r['cells']} cells orange or red "
            f"({r['people_orange_or_red']:,} people); {WARD}: {r['ward_orange_or_red']}"
            f" of {r['ward_cells']}; labelled flood cells warned {r['labelled_warned']}"
            f" of {r['labelled_cells']}"
        )

    # 2. Hill segment ----------------------------------------------------------------------------
    with steps.step("hill countdown", BURST, "Stage 32b") as s:
        c = upstream.countdown("sikkim", lake=SIKKIM_LAKE, at=BURST)
        at = upstream.arrival_at(c, *CHUNGTHANG)
        reported_h = (CHUNGTHANG_REPORTED - BURST).total_seconds() / 3600
        result["hill"] = {
            "lake": SIKKIM_LAKE,
            "path_km": c["path_km"],
            "corridor_cells": len(c["cells"]),
            "people": c["people"],
            "chungthang": {k: at[k] for k in ("km", "fast_h", "slow_h")} if at else None,
            "reported_h": round(reported_h, 2),
            "inside": bool(at and at["fast_h"] <= reported_h <= at["slow_h"]),
        }
        h = result["hill"]
        s["done"].append(
            f"path {h['path_km']} km, {h['corridor_cells']} cells, {h['people']:,} people; "
            + (
                f"Chungthang at {at['km']} km: {at['fast_h']}-{at['slow_h']} h after the burst, "
                f"reported {h['reported_h']} h: {'inside' if h['inside'] else 'OUTSIDE'} the window"
                if at
                else "Chungthang is not in the corridor"
            )
        )

    # 3. Drill alert -----------------------------------------------------------------------------
    private = alert_keys.load()
    t0 = datetime.now(UTC).replace(microsecond=0)
    with steps.step("drill alert", t0, "Stages 13, 40") as s:
        alert = drill.start(WARD, "flood", "red", 60, now=t0, private=private)
        made["alerts"].append(alert.alert_id)
        remember()
        with db_engine.connect() as conn:
            m = conn.execute(
                text(
                    "SELECT approved_by, run_id, is_test FROM alert_messages WHERE "
                    "alert_id = :a AND sequence = 1"
                ),
                {"a": alert.alert_id},
            ).one()
        result["drill"] = {
            "alert_id": alert.alert_id,
            "severity": alert.severity.value,
            "approved_by": m.approved_by,
            "run_id": m.run_id,
            "is_test": m.is_test,
            "key_id": alert.key_id,
            "issued_at": alert.issued_at,
        }
        s["done"].append(
            f"{alert.alert_id}: TEST red flood, approved by {m.approved_by}, signed {alert.key_id}"
        )

    # 4. Delivery --------------------------------------------------------------------------------
    firebase = StandInFirebase()
    service = Service(
        sms=channels.SimulatedSMS(OUT / "sms_outbox.jsonl"),
        push=NoPush(),
        fcm=firebase.channel(),
        cap=channels.CapFeed(OUT / "cap"),
    )

    def deliver_only(now: datetime) -> dict:
        """The ordinary delivery pass, without the fallback pass (run below on its own clock)."""
        out_: dict = {}
        with SessionLocal.begin() as session:
            for message in due(session, now, alert.alert_id):
                for row in service.deliver(session, message, now):
                    key = (row.channel, row.status)
                    out_[key] = out_.get(key, 0) + 1
        return out_

    with steps.step("delivery", t0, "Stages 18, 37-38") as s:
        t = time.perf_counter()
        counts = deliver_only(t0)
        result["delivery"] = {
            "counts": {f"{c} {st}": n for (c, st), n in sorted(counts.items())},
            "seconds": round(time.perf_counter() - t, 3),
            "topics": [m_["topic"] for m_ in firebase.messages if "topic" in m_],
            "payload_bytes": max(
                (
                    len(json.dumps(m_["data"], ensure_ascii=False).encode())
                    for m_ in firebase.messages
                ),
                default=0,
            ),
            "languages": sorted(
                k[5:] for m_ in firebase.messages for k in m_["data"] if k.startswith("text_")
            ),
        }
        d = result["delivery"]
        s["done"].append(
            f"{d['counts']} in {d['seconds']} s; topic {d['topics']}, "
            f"{d['payload_bytes']} bytes, wording {d['languages']}"
        )

    # 5. Phones ----------------------------------------------------------------------------------
    trusted = app_keys("alert_keys.json")
    here = h3.latlng_to_cell(*HERE, 8)
    if "flood" not in pack["cells"].get(here, {}):
        here = sorted(c_ for c_ in ward_cells if "flood" in pack["cells"].get(c_, {}))[0]
    there = sorted(set(pack["areas"][ELSEWHERE]) - ward_cells)[0]
    phones = {"in " + WARD: (Phone(1), here), "in " + ELSEWHERE: (Phone(2), there)}
    with steps.step("phones decide", t0, "Stages 37-38") as s:
        body = json.loads(next(m_ for m_ in firebase.messages if "topic" in m_)["data"]["alert"])
        result["phones"] = {}
        for name, (phone, cell) in phones.items():
            t = time.perf_counter()
            ok, why = phone.check(Packet(body, 0), trusted, t0 + timedelta(seconds=5))
            act = alarm.action(body, route_pack.areas_of(pack, cell)) if ok else None
            ms = (time.perf_counter() - t) * 1000
            result["phones"][name] = {"cell": cell, "check": why, "action": act, "ms": round(ms, 2)}
            s["done"].append(f"phone {name} (cell {cell}): {why}, {act} ({ms:.1f} ms)")
        forged = dict(body, severity="orange")
        result["phones"]["forged"] = Phone(3).check(Packet(forged, 0), trusted, t0)[1]
        s["done"].append(f"the same message with one field changed: {result['phones']['forged']}")

    # 6. Way out ---------------------------------------------------------------------------------
    with steps.step("way out", t0, "Stages 34-35, 39") as s:
        pack_ok = route_pack.check(pack, app_keys("pack_keys.json"), t0)
        street = route_pack.read(latest_pack(map_pack.OUT_DIR, "mumbai"))
        map_ok = map_pack.check(street, app_keys("pack_keys.json"), t0)
        rows = pack["cells"][here]["flood"]
        kind, place_i, km, minutes, flagged, line_i = next(
            (r_ for r_ in rows if r_[0] == "shelter"), rows[0]
        )
        place = pack["places"][place_i]
        line = route_pack.unroll(pack, line_i)
        start = escape.guide(line, *line[0], minutes)
        mid = line[len(line) // 2]
        midway = escape.guide(line, *mid, minutes)
        off = escape.guide(line, mid[0] + 0.0015, mid[1] + 0.0015, minutes)  # ~200 m away
        end = escape.guide(line, *line[-1], minutes)
        result["way_out"] = {
            "route_pack": {"sequence": pack["sequence"], "check": pack_ok[1]},
            "map_pack": {"sequence": street["sequence"], "check": map_ok[1]},
            "cell": here,
            "kind": kind,
            "place": place[1],
            "category": place[2],
            "km": km,
            "minutes": minutes,
            "flagged_m": flagged,
            "points": len(line),
            "guidance": {
                name: {k: g[k] if k == "state" else round(g[k], 1) for k in keys_}
                for name, g, keys_ in (
                    ("start", start, ("state", "left_m", "left_min")),
                    ("midway", midway, ("state", "left_m", "left_min")),
                    ("off_route", off, ("state", "off_m")),
                    ("end", end, ("state", "left_m")),
                )
            },
        }
        w = result["way_out"]
        s["done"].append(
            f"route pack #{pack['sequence']} {pack_ok[1]}, street map "
            f"#{street['sequence']} {map_ok[1]}; {kind}: {place[1]}, {km} km, "
            f"{minutes} min; guidance {w['guidance']['start']['state']} -> "
            f"{w['guidance']['midway']['left_min']} min left midway -> "
            f"{w['guidance']['off_route']['state']} -> {w['guidance']['end']['state']}"
        )

    # 7. Check-ins -------------------------------------------------------------------------------
    from status import checkins

    with steps.step("check-ins", t0 + timedelta(minutes=1), "Stage 40") as s:
        with SessionLocal.begin() as session:
            a = checkins.register(session, [WARD], "mr", True, True, t0 - timedelta(days=1))
            b = checkins.register(
                session, [WARD], "mr", True, True, t0 - timedelta(days=1), sms_number=BACKUP
            )
            made["devices"] += [a["device_id"], b["device_id"]]
            sub_b = session.execute(
                text("SELECT id FROM subscribers WHERE fallback_for = :d"), {"d": b["device_id"]}
            ).scalar()
            made["subscribers"].append(sub_b)
            remember()
            got = checkins.receipt(
                session,
                a["device_id"],
                a["secret"],
                alert.alert_id,
                1,
                "push",
                t0 + timedelta(seconds=20),
            )
            asked = checkins.app_status(
                session,
                a["device_id"],
                a["secret"],
                alert.alert_id,
                "help",
                t0 + timedelta(minutes=1),
                here,
            )
        result["checkins"] = {
            "receipt_stored": got,
            "help_status": asked["status_id"],
            "backup_hint": b["sms_fallback"],
        }
        s["done"].append(
            f"phone A confirmed after 20 s and asked for help (cell {here}); "
            f"phone B checked in with backup {b['sms_fallback']} and stays silent"
        )

    # 8. SMS fallback ----------------------------------------------------------------------------
    gateway_key = secrets.token_bytes(32)  # this run's bridge only; the real key is not read
    clock = [t0.timestamp()]
    bridge = TestClient(
        sms_bridge.create_app(
            key=gateway_key,
            contact_key=keys.load_contact(),
            clock=lambda: clock[0],
            hosts=["testserver"],
        )
    )

    def bridge_call(path, body):
        from delivery import gateway

        raw = json.dumps(body).encode()
        now_s = int(clock[0])
        r_ = bridge.post(
            path,
            content=raw,
            headers={
                "x-hz-time": str(now_s),
                "content-type": "application/json",
                "x-hz-sign": gateway.sign(gateway_key, "POST", path, now_s, raw),
            },
        )
        r_.raise_for_status()
        return r_.json()

    def phone_b_takes(at: datetime) -> list[dict]:
        clock[0] = at.timestamp()
        texts = [t_ for t_ in bridge_call("/gateway/outbox", {"max": 5})["texts"]]
        for t_ in texts:
            bridge_call("/gateway/sent", {"id": t_["id"], "ok": True, "detail": "stand-in"})
        return texts

    with steps.step("SMS fallback", t0 + timedelta(minutes=3, seconds=5), "Stage 40") as s:
        early_at, due_at = (
            t0 + timedelta(minutes=2, seconds=50),
            t0 + timedelta(minutes=3, seconds=5),
        )
        with SessionLocal.begin() as session:
            early = fallback.run(session, early_at, channels.GatewaySMS(), alert.alert_id)
        with SessionLocal.begin() as session:
            on_time = fallback.run(session, due_at, channels.GatewaySMS(), alert.alert_id)
        texts = [t_ for t_ in phone_b_takes(due_at) if t_["to"] == BACKUP]
        result["fallback"] = {
            "at_2m50s": len(early),
            "at_3m05s": len(on_time),
            "texts": len(texts),
            "to_backup": bool(texts),
            "body": texts[0]["body"] if texts else None,
        }
        s["done"].append(
            f"2 min 50 s: {len(early)} texts; 3 min 05 s: {len(on_time)}; "
            f"the bridge handed "
            f"{len(texts)} to the gateway: {texts[0]['body'][:60] if texts else ''}…"
        )

    # 9. SMS reply -------------------------------------------------------------------------------
    reply_at = t0 + timedelta(minutes=5)
    with steps.step("SMS reply", reply_at, "Stage 40") as s:
        clock[0] = reply_at.timestamp()
        got = bridge_call(
            "/gateway/inbound",
            {"from": BACKUP, "body": "मदत हवी", "received_at": reply_at.isoformat()},
        )
        made["inbox"].append(got["inbox_id"])
        remember()
        answer = [
            t_ for t_ in phone_b_takes(reply_at + timedelta(seconds=15)) if t_["to"] == BACKUP
        ]
        result["reply"] = {
            "verdict": got["verdict"],
            "alert_id": got["alert_id"],
            "status_id": got["status_id"],
            "confirmation": answer[0]["body"] if answer else None,
        }
        s["done"].append(
            f"'मदत हवी' read as {got['verdict']}, linked to {got['alert_id']}; "
            f"answered: {answer[0]['body'] if answer else 'nothing'}"
        )

    # 10. Console --------------------------------------------------------------------------------
    from console import views

    with steps.step("console", reply_at + timedelta(minutes=1), "Stages 22, 40") as s:
        with db_engine.connect() as conn:
            counts_ = views.checkins(conn, [alert.alert_id], reply_at + timedelta(minutes=1))
            calls = views.help_requests(conn, reply_at + timedelta(minutes=1), alert.alert_id)
        ck = counts_.get(alert.alert_id, {})
        shown = json.dumps(calls, default=str, ensure_ascii=False)
        result["console"] = {
            "checkins": ck,
            "calls_for_help": len(calls),
            "sources": sorted(c_["source"] for c_ in calls),
            "hints": sorted(c_["hint"] or "" for c_ in calls),
            "full_number_shown": BACKUP in shown or BACKUP[3:] in shown,
        }
        s["done"].append(
            f"check-ins {ck}; calls for help {len(calls)} "
            f"({', '.join(result['console']['sources'])}), shown as "
            f"{result['console']['hints']}"
        )

    # 11. All clear ------------------------------------------------------------------------------
    # The cancel is signed on the real clock: a drill operator's code is used once, so a cancel
    # dated ahead would use up the codes until then. If the start used the codes of this 30 s
    # step, the run waits for the next step, as a person would.
    from drills import operator as drill_operator

    with SessionLocal() as session:
        ready = drill_operator.ready_at(session, datetime.now(UTC))
    waited = max(0.0, (ready - datetime.now(UTC)).total_seconds())
    time.sleep(waited)
    end_at = datetime.now(UTC).replace(microsecond=0)
    with steps.step("all clear", end_at, "Stage 40") as s:
        firebase.messages.clear()
        cancel = drill.cancel(alert.alert_id, "end-to-end run over", now=end_at, private=private)
        counts = deliver_only(end_at)
        with SessionLocal.begin() as session:
            follow = fallback.run(
                session, end_at + timedelta(seconds=30), channels.GatewaySMS(), alert.alert_id
            )
        texts = [t_ for t_ in phone_b_takes(end_at + timedelta(seconds=40)) if t_["to"] == BACKUP]
        body = json.loads(next(m_ for m_ in firebase.messages if "topic" in m_)["data"]["alert"])
        phone, cell = phones["in " + WARD]
        ok, why = phone.check(Packet(body, 0), trusted, end_at + timedelta(seconds=2))
        act = alarm.action(body, route_pack.areas_of(pack, cell), held=True) if ok else None
        result["all_clear"] = {
            "sequence": cancel.sequence,
            "phone": f"{why}, {act}",
            "delivery": {f"{c} {st}": n for (c, st), n in sorted(counts.items())},
            "sms_follow": len(follow),
            "sms_taken": len(texts),
            "waited_s": round(waited, 1),
        }
        s["done"].append(
            f"cancel #{cancel.sequence} (after {waited:.0f} s for the drill operator's next "
            f"code): phone in {WARD} {why} -> {act}; the "
            f"cancel follows by SMS ({len(texts)} text)"
        )

    result["total_seconds"] = round(time.perf_counter() - began, 1)
    with db_engine.connect() as conn:
        result["drill_report"] = str(
            drill_report.write(conn, alert.alert_id, out=OUT).relative_to(ROOT).as_posix()
        )
    # The texts of this run are done with: they would count against the gateway's daily cap.
    with db_engine.begin() as conn:
        conn.execute(
            text("DELETE FROM sms_outbox WHERE alert_id = :a OR subscriber_id = ANY(:s)"),
            {"a": alert.alert_id, "s": made["subscribers"]},
        )
    result["models_untouched"] = model_files() == before
    result["steps"] = steps.rows
    result["finished"] = datetime.now(UTC)
    (OUT / "e2e2.json").write_text(
        json.dumps(result, indent=1, default=str, ensure_ascii=False), encoding="utf-8"
    )
    print(f"Second-plan run done in {result['total_seconds']} s: {OUT.relative_to(ROOT)}")
    return result


def problems(r: dict) -> list[str]:
    """The done-when: every link happened as it should."""
    out = []
    d, ph, w = r.get("drill") or {}, r.get("phones") or {}, r.get("way_out") or {}
    if not d.get("is_test") or d.get("approved_by") != "drill-operator":
        out.append("the drill alert is not a TEST alert approved by the drill operator")
    if not str(d.get("run_id", "")).startswith("drill-"):
        out.append("the drill alert has no drill run")
    if not (r.get("delivery") or {}).get("topics"):
        out.append("nothing went to the region's topic")
    if (ph.get(f"in {WARD}") or {}).get("action") != "ring":
        out.append(f"the phone in {WARD} did not ring")
    if (ph.get(f"in {ELSEWHERE}") or {}).get("action") != "elsewhere":
        out.append(f"the phone in {ELSEWHERE} did not keep quiet")
    if ph.get("forged") != "bad signature":
        out.append("a changed message was not refused")
    if (w.get("route_pack") or {}).get("check") != "accepted" or (w.get("map_pack") or {}).get(
        "check"
    ) != "accepted":
        out.append("a pack failed the phone's check")
    g = w.get("guidance") or {}
    if (g.get("end") or {}).get("state") != "arrived" or (g.get("off_route") or {}).get(
        "state"
    ) != "off_route":
        out.append("the guidance did not see off-route and arrival")
    f = r.get("fallback") or {}
    if f.get("at_2m50s") != 0 or f.get("at_3m05s") != 1 or not f.get("to_backup"):
        out.append("the SMS fallback did not come exactly once, after 3 minutes")
    rp = r.get("reply") or {}
    if rp.get("verdict") != "help" or rp.get("alert_id") != d.get("alert_id"):
        out.append("the SMS reply was not read as help for the alert")
    c = r.get("console") or {}
    if c.get("calls_for_help", 0) < 2 or c.get("full_number_shown"):
        out.append("the console does not list both calls for help with masked numbers")
    a = r.get("all_clear") or {}
    if not str(a.get("phone", "")).endswith("clear") or a.get("sms_taken") != 1:
        out.append("the cancel did not clear the phone and follow by SMS")
    if not r.get("models_untouched"):
        out.append("a model file changed")
    return out


def markdown(r: dict, missing: list[str]) -> str:
    cr, h, d, de = r["cell_risk"], r["hill"], r["drill"], r["delivery"]
    w, f, rp, c, a = r["way_out"], r["fallback"], r["reply"], r["console"], r["all_clear"]
    ph = r["phones"]
    rows = "\n".join(
        f"| {i} | {s['step']} | {s['story_at'] or ''} | {s['stage']} | {'; '.join(s['done'])} "
        f"| {s['seconds']} |".replace("\n", " ")
        for i, s in enumerate(r["steps"], 1)
    )
    status = "met" if not missing else "NOT met: " + "; ".join(missing)
    ct = h["chungthang"] or {}
    return f"""# End-to-end run of the second plan (Stage 43)

Done when: "one command runs the second plan's chain, from cell risk to a phone's call for help,
with measured timings". **Status: {status}.** One run of `python -m scripts.e2e2`, finished
{ist(datetime.fromisoformat(str(r["finished"])))}, {r["total_seconds"]} s on this laptop.

The story goes on from Stage 23 (`docs/e2e.md`): 19 Aug 2025, a real Mumbai flood day, ward
F-N (Sion, Matunga), with a hill segment from Sikkim. Everything is TEST; the drill is run on
today's clock, because alerts, receipts and texts are about now. Firebase is a stand-in here,
and the SMS gateway phone is played by the bridge's own test client: the real phones are the
phone drill in `docs/drills.md`. No model was trained or changed (model files checked:
{"untouched" if r["models_untouched"] else "CHANGED"}).

## The run

| # | Step | As at | Stage | What happened | Seconds |
| ---: | --- | --- | --- | --- | ---: |
{rows}

## What it shows

- **Cells, not wards (Stages 26, 31).** On 19 Aug 2025 flood v2 put {cr["orange_or_red"]} of
  {cr["cells"]} Mumbai cells at orange or red ({cr["people_orange_or_red"]:,} people), and
  {cr["ward_orange_or_red"]} of {WARD}'s {cr["ward_cells"]} cells. It warned
  {cr["labelled_warned"]} of the {cr["labelled_cells"]} cells labelled flooded that day. The
  rain is IMD's as a perfect forecast, so this is an upper bound.
- **Hills: the countdown (Stage 32b).** From the South Lhonak burst at 22:13 IST the path runs
  {h["path_km"]} km through {h["corridor_cells"]} cells with {h["people"]:,} people. Chungthang
  ({ct.get("km", "–")} km) is reached {ct.get("fast_h", "–")}–{ct.get("slow_h", "–")} h after the
  burst; it was hit about {h["reported_h"]} h after: **{"inside" if h["inside"] else "outside"}
  the window**.
- **One alert, approved and signed (Stages 13, 40).** `{d["alert_id"]}`, red, approved by
  `{d["approved_by"]}` with its own authenticator secret, run `{d["run_id"]}`.
- **To the region, decided on the phone (Stages 37-38).** Delivery took {de["seconds"]} s; one
  Firebase message to `{", ".join(de["topics"])}` ({de["payload_bytes"]} bytes, wording in
  {", ".join(de["languages"])}). The phone in {WARD} **{ph[f"in {WARD}"]["action"]}s**
  ({ph[f"in {WARD}"]["ms"]} ms to check and decide); the phone in {ELSEWHERE} decides
  **{ph[f"in {ELSEWHERE}"]["action"]}**. The server never learns either cell. The same message
  with one field changed: **{ph["forged"]}**.
- **The way out, offline (Stages 34-35, 39).** Route pack #{w["route_pack"]["sequence"]}
  {w["route_pack"]["check"]}, street map #{w["map_pack"]["sequence"]} {w["map_pack"]["check"]}
  with the keys the app ships. From cell `{w["cell"]}`: {w["kind"]} **{w["place"]}**,
  {w["km"]} km, about {w["minutes"]} min on foot, {w["flagged_m"]} m on flagged road. Guidance:
  {w["guidance"]["start"]["left_m"]} m to go at the start, {w["guidance"]["midway"]["left_min"]}
  min left midway, **off route** {w["guidance"]["off_route"]["off_m"]} m away, **arrived** at
  the end.
- **After the alert (Stage 40).** Phone A confirmed and asked for help with its cell. Phone B
  never confirmed: no text at 2 min 50 s, **one text at 3 min 05 s** to
  {r["checkins"]["backup_hint"]}:

  > {f["body"]}

  Its owner answered "मदत हवी": read as **{rp["verdict"]}**, linked to the alert, and confirmed:

  > {rp["confirmation"]}
- **On the console.** Check-ins: {c["checkins"].get("confirmed", "–")} of
  {c["checkins"].get("phones", "–")} phones confirmed, {c["checkins"].get("help", "–")} need
  help, {c["checkins"].get("sms_fallbacks", "–")} SMS fallback. {c["calls_for_help"]} calls for
  help ({", ".join(c["sources"])}), numbers shown as {", ".join(h_ or "–" for h_ in c["hints"])}.
  A full number is shown only after a fresh authenticator code (tested in
  `tests/test_after_alert.py`).
- **All clear.** Cancel #{a["sequence"]}: the phone {a["phone"]}; the cancel followed by SMS
  to the number that had the alert by SMS ({a["sms_taken"]} text).

Drill report of this run: `{r["drill_report"]}`.
"""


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
        args.report.write_text(markdown(result, missing), encoding="utf-8", newline="\n")
        print(f"Wrote {args.report}")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())

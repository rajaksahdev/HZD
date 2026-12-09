"""Cross-language test vectors for the Android app (Stage 36): what Python signs, accepts and
refuses, written down so the Kotlin core must agree byte for byte.

python -m scripts.android_vectors              write android/core/src/test/resources/vectors.json
python -m scripts.android_vectors --app-keys   write the app's trusted pack keys (public halves,
                                               from the pack_keys table) to its assets

The vectors are signed with a **test-only** key derived from a fixed, public seed (TEST_SEED), so
the file is the same every run and the key can never be trusted by anything real: it is neither
in alert_keys nor in pack_keys, and its key ids are listed only inside the vectors.

Contents:
- `canonical`: JSON texts and Python's canonical bytes for them (alerts.keys.canonical), with
  awkward numbers (1e-05, 1e+16, -0.0, 0.1 + 0.2) and strings (quotes, controls, Devanagari);
- `packs`: route packs with `now`, `last_sequence` and Python's verdict (models.route_pack.check);
  the first is a real slice of the Mumbai pack when one is built, re-signed with the test key;
- `alerts`: alert messages with Python's verdict (relay.device.Phone.check);
- `unroll`: whole route lines rebuilt from fragments (models.route_pack.unroll).
"""

import argparse
import base64
import copy
import hashlib
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from alerts import keys, pack_keys
from api.config import ROOT
from models import route_pack as rp

OUT = ROOT / "android" / "core" / "src" / "test" / "resources" / "vectors.json"
APP_KEYS = ROOT / "android" / "app" / "src" / "main" / "assets" / "pack_keys.json"
APP_ALERT_KEYS = APP_KEYS.with_name("alert_keys.json")
TEST_SEED = b"hazardlens test vectors: never trust this key"
NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)


def test_key(label: str) -> Ed25519PrivateKey:
    return Ed25519PrivateKey.from_private_bytes(hashlib.sha256(TEST_SEED + label.encode()).digest())


def b64(private) -> str:
    return base64.b64encode(keys.public_raw(private)).decode()


CANONICAL_CASES = [
    '{"b": 1, "a": [1.0, 2.5, -0.0, 1e-05, 0.0001, 1e+16, 1234567890123456.0, '
    "0.30000000000000004]}",
    '{"z": "quote \\" and backslash \\\\ and tab \\t and nl \\n", "y": "\\u0001\\u001f"}',
    '{"name": "\\u0938\\u093e\\u0902\\u0917\\u0932\\u0940", "n": null, "t": true, "f": false}',
    '{"big": 12345678901234567890, "neg": -7, "nested": {"k": [{"b": 2, "a": 1}]}}',
    '{"lat": 19.001234, "lon": 72.80123, "km": 0.07, "x": 100.0, "e": 2.5e-07, "m": 1.5e+300}',
]


def canonical_cases() -> list[dict]:
    return [
        {"json": t, "canonical": keys.canonical(json.loads(t)).decode()} for t in CANONICAL_CASES
    ]


def sample_pack(private, sequence: int = 3) -> dict:
    """A slice of the built Mumbai pack (20 cells) re-signed with the test key, or a small
    synthetic pack when none is built."""
    path = sorted((rp.OUT_DIR).glob("mumbai_*.json.gz"))
    if path:
        full = rp.read(path[-1])
        cells = dict(list(sorted(full["cells"].items()))[:20])
        need = set()
        for rows in cells.values():
            for prof_rows in rows.values():
                for row in prof_rows:
                    i = row[5]
                    while i >= 0 and i not in need:
                        need.add(i)
                        i = full["lines"][i][1]
        order = {old: new for new, old in enumerate(sorted(need))}
        lines = [[full["lines"][o][0], order.get(full["lines"][o][1], -1), full["lines"][o][2]]
                 for o in sorted(need)]  # fmt: skip
        places_used = sorted({row[1] for r in cells.values() for p in r.values() for row in p})
        pmap = {old: new for new, old in enumerate(places_used)}
        for rows in cells.values():
            for prof_rows in rows.values():
                for row in prof_rows:
                    row[1], row[5] = pmap[row[1]], order[row[5]]
        body = {k: v for k, v in full.items() if k not in ("key_id", "signature")}
        body.update(cells=cells, lines=lines, places=[full["places"][i] for i in places_used])
        if "areas" in full:  # Stage 38: the signed area map, cut to the slice's cells
            body["areas"] = {a: [c for c in cs if c in cells] for a, cs in full["areas"].items()
                             if any(c in cells for c in cs)}  # fmt: skip
    else:
        body = {"format": rp.FORMAT, "format_version": rp.FORMAT_VERSION, "region": "mumbai",
                "profiles": ["none"], "note": rp.NOTE,
                "places": [["osm:w1", "Sā school \"A\"", "school", 19.001234, 72.80123, 300, True]],
                "lines": [[rp.encode([(19.0, 72.8), (19.001234, 72.80123)]), -1, -1]],
                "cells": {"88608b0001fffff": {"none": [["shelter", 0, 0.16, 2, 0, 0]]}},
                }  # fmt: skip
    body["sequence"] = sequence
    body["created_at"] = NOW.isoformat(timespec="seconds")
    body["expires_at"] = (NOW + timedelta(days=rp.EXPIRY_DAYS)).isoformat(timespec="seconds")
    return rp.sign(body, private)


def pack_vectors(pack_key, alert_key) -> list[dict]:
    trusted = {pack_keys.key_id(keys.public_raw(pack_key)): b64(pack_key)}
    good = sample_pack(pack_key)
    stranger = sample_pack(test_key("stranger pack"))
    as_alert = {k: v for k, v in good.items() if k not in ("key_id", "signature")}
    as_alert["key_id"] = keys.key_id(keys.public_raw(alert_key))
    as_alert["signature"] = keys.sign(alert_key, as_alert)
    tampered = copy.deepcopy(good)
    first_cell = next(iter(tampered["cells"].values()))
    first_row = next(iter(first_cell.values()))[0]
    first_row[3] += 1  # one minute shorter walk claimed
    cases = [
        ("genuine", good, NOW, 2),
        ("genuine, first pack on the phone", good, NOW, 0),
        ("repeat", good, NOW, 3),
        ("old", good, NOW, 4),
        ("expired", good, NOW + timedelta(days=31), 2),
        ("tampered walking time", tampered, NOW, 2),
        ("unknown key", stranger, NOW, 2),
        ("signed with the alert key", as_alert, NOW, 2),
        ("not a route pack", {**good, "format": "hazardlens.alert"}, NOW, 2),
        ("unknown version", {**good, "format_version": 2}, NOW, 2),
    ]
    out = []
    for name, pack, now, last in cases:
        ok, why = rp.check(pack, trusted, now, last)
        out.append({"name": name, "pack": pack, "now": now.isoformat(), "last_sequence": last,
                    "ok": ok, "reason": why})  # fmt: skip
    return out


def alert_vectors(alert_key, pack_key) -> tuple[dict, list[dict]]:
    from api.schemas import MessageType, Severity
    from relay import alarm, attack
    from relay.device import Packet, Phone

    trusted = {keys.key_id(keys.public_raw(alert_key)): b64(alert_key)}
    msgs = attack.messages(alert_key, test_key("attacker"))
    kid = pack_keys.key_id(keys.public_raw(pack_key))
    with_pack_key = attack.signed(pack_key, **{
        **{k: v for k, v in msgs["first"].items() if k not in ("signature",)},
        "key_id": kid, "sequence": 1})  # fmt: skip
    now = attack.START + timedelta(minutes=5)
    phone = Phone(1)
    seq = [("first", msgs["first"]), ("repeat", msgs["first"]), ("update", msgs["update"]),
           ("older again", msgs["first"]), ("forged", msgs["forged"]),
           ("altered", msgs["altered"]), ("own key", msgs["own key"]),
           ("expired", msgs["expired"]), ("malformed", msgs["malformed"]),
           ("signed with the pack key", with_pack_key)]  # fmt: skip
    # Stage 37: one alert through every alarm action (orange, red, downgrade, cancel, after).
    base = {k: v for k, v in msgs["first"].items() if k not in ("signature", "sequence",
            "severity", "message_type", "action_code", "schema_version")}  # fmt: skip
    base["alert_id"] = "flood-K-W-20260708-alarm"

    def step(n, severity, kind, code):
        return attack.signed(alert_key, **base, sequence=n, severity=Severity(severity),
                             message_type=MessageType(kind), action_code=code)  # fmt: skip

    seq += [("alarm: orange alert", step(1, "orange", "alert", "FLOOD_AVOID_LOW_ROADS")),
            ("alarm: red update", step(2, "red", "update", "FLOOD_MOVE_UP")),
            ("alarm: downgraded to orange", step(3, "orange", "update", "FLOOD_AVOID_LOW_ROADS")),
            ("alarm: cancel", step(4, "red", "cancel", "ALL_CLEAR")),
            ("alarm: after the cancel", step(5, "red", "update", "FLOOD_MOVE_UP"))]  # fmt: skip
    out = []
    for name, body in seq:
        ok, why = phone.check(Packet(body, 0), trusted, now)
        out.append({"name": name, "body": body, "ok": ok, "reason": why,
                    "action": alarm.action(body) if ok else None})  # fmt: skip
    return {"trusted": trusted, "now": now.isoformat(), "sequence": out}, out


def cell_vectors() -> list[dict]:
    """Stage 38: points and the res-8 H3 cell Python's h3 puts them in; the phone must agree."""
    import random

    import h3

    import regions

    rng = random.Random(38)
    out = []
    for name in regions.names():
        min_lon, min_lat, max_lon, max_lat = regions.load(name).bbox
        for _ in range(10):
            lat = round(rng.uniform(min_lat, max_lat), 6)
            lon = round(rng.uniform(min_lon, max_lon), 6)
            out.append({"region": name, "lat": lat, "lon": lon,
                        "cell": h3.latlng_to_cell(lat, lon, 8)})  # fmt: skip
    return out


def area_vectors(alert_key, pack: dict) -> dict:
    """Stage 38: one alert (K-W: orange, red, cancel) seen by phones in different places, each
    with Python's verdict and action (relay/alarm.py). `held` = the phone already shows the
    alert, so an update or cancel reaches it after a move."""
    from api.schemas import MessageType, Severity
    from relay import alarm, attack
    from relay.device import Packet, Phone

    base = {k: v for k, v in attack.messages(alert_key, test_key("attacker"))["first"].items()
            if k not in ("signature", "sequence", "severity", "message_type", "action_code",
                         "schema_version")}  # fmt: skip
    base["alert_id"] = "flood-K-W-20260708-area"
    msgs = [attack.signed(alert_key, **base, sequence=n, severity=Severity(sev),
                          message_type=MessageType(kind), action_code=code)
            for n, sev, kind, code in ((1, "orange", "alert", "FLOOD_AVOID_LOW_ROADS"),
                                       (2, "red", "update", "FLOOD_MOVE_UP"),
                                       (3, "red", "cancel", "ALL_CLEAR"))]  # fmt: skip
    trusted = {keys.key_id(keys.public_raw(alert_key)): b64(alert_key)}
    now = attack.START + timedelta(minutes=5)
    runs = {"in K-W": [["K-W"]] * 3, "in K-W and L": [["K-W", "L"]] * 3,
            "elsewhere (L)": [["L"]] * 3, "unknown place": [None] * 3,
            "moved from K-W to L": [["K-W"], ["K-W"], ["L"]],
            "moved from L to K-W": [["L"], ["K-W"], ["K-W"]]}  # fmt: skip
    out = []
    for name, places in runs.items():
        phone, shown, cases = Phone(9), set(), []
        for body, areas in zip(msgs, places, strict=True):
            ok, why = phone.check(Packet(body, 0), trusted, now)
            act = None
            if ok:
                act = alarm.action(body, None if areas is None else set(areas),
                                   held=body["alert_id"] in shown)  # fmt: skip
                if act == "clear":
                    shown.discard(body["alert_id"])
                elif act != "elsewhere":
                    shown.add(body["alert_id"])
            cases.append({"body": body, "areas": areas, "ok": ok, "reason": why, "action": act})
        out.append({"name": name, "cases": cases})
    pack_areas = {c: sorted(rp.areas_of(pack, c)) for c in sorted(pack["cells"])}
    return {"trusted": trusted, "now": now.isoformat(), "runs": out, "pack_areas": pack_areas}


def sample_map(private, route: list, sequence: int = 2) -> dict:
    """Stage 39: the built Mumbai map cut to the lines near some routes (300 m around them),
    re-signed with the test key, or a small synthetic map when none is built."""
    from models import map_pack as mp

    lats, lons = [p[0] for p in route], [p[1] for p in route]
    pad = 300 / 111_320
    box = (min(lons) - pad, min(lats) - pad, max(lons) + pad, max(lats) + pad)

    def near(enc):
        return any(box[1] <= la <= box[3] and box[0] <= lo <= box[2] for la, lo in rp.decode(enc))

    built = sorted(mp.OUT_DIR.glob("mumbai_*.json.gz"))
    if built:
        full = rp.read(built[-1])
        roads = {c: [s for s in full["roads"][c] if near(s)] for c in mp.CLASSES}
        water = [s for s in full["water"] if near(s)]
        areas = [[a, n, [s for s in ls if near(s)]] for a, n, ls in full["areas"]]
        areas = [a for a in areas if a[2]]
    else:
        roads = {"major": [rp.encode(route)], "minor": [], "path": []}
        water, areas = [], []
    return rp.sign(mp.body_for("mumbai", roads, water, areas, box, sequence, NOW), private)


def map_vectors(pack_key, alert_key, route: list) -> list[dict]:
    """Maps are checked by the same code as route packs, with their own format."""
    from models import map_pack as mp

    trusted = {pack_keys.key_id(keys.public_raw(pack_key)): b64(pack_key)}
    good = sample_map(pack_key, route)
    as_alert = {k: v for k, v in good.items() if k not in ("key_id", "signature")}
    as_alert["key_id"] = keys.key_id(keys.public_raw(alert_key))
    as_alert["signature"] = keys.sign(alert_key, as_alert)
    tampered = copy.deepcopy(good)
    tampered["roads"]["minor"] = tampered["roads"]["minor"][1:]  # a street taken away
    route_pack = sample_pack(pack_key)
    cases = [
        ("genuine", good, NOW, 1),
        ("expired", good, NOW + timedelta(days=mp.EXPIRY_DAYS + 1), 1),
        ("old", good, NOW, 3),
        ("tampered street", tampered, NOW, 1),
        ("unknown key", sample_map(test_key("stranger pack"), route), NOW, 1),
        ("signed with the alert key", as_alert, NOW, 1),
        ("a route pack offered as a map", route_pack, NOW, 1),
    ]
    out = []
    for name, pack, now, last in cases:
        ok, why = mp.check(pack, trusted, now, last)
        out.append({"name": name, "pack": pack, "now": now.isoformat(), "last_sequence": last,
                    "ok": ok, "reason": why})  # fmt: skip
    # And the other way round: a map is never taken for a route pack.
    ok, why = rp.check(good, trusted, NOW, 1)
    out.append({"name": "a map offered as a route pack", "pack": good, "now": NOW.isoformat(),
                "last_sequence": 1, "ok": ok, "reason": why, "as": "route_pack"})  # fmt: skip
    return out


def escape_vectors(pack: dict) -> list[dict]:
    """Stage 39: people at points on, beside, far from and at the end of a few routes, with
    Python's guidance (relay/escape.py) for each."""
    from relay import escape

    routes = []
    for cell, rows in sorted(pack["cells"].items()):
        for prof, prof_rows in sorted(rows.items()):
            for row in prof_rows:
                routes.append((cell, prof, row[0], row[3], row[5]))
    picked, seen = [], set()
    for r in sorted(routes, key=lambda r: (-len(rp.unroll(pack, r[4])), r[0], r[1], r[2])):
        line = tuple(rp.unroll(pack, r[4]))
        if line not in seen and r[0] not in {p[0] for p in picked}:
            picked.append(r)
            seen.add(line)
        if len(picked) == 3:
            break
    out = []
    for cell, prof, kind, minutes, line_ix in picked:
        line = rp.unroll(pack, line_ix)
        lat0, lon0 = line[0]
        pts = [escape.to_local(a, b, lat0, lon0) for a, b in line]
        cum = [0.0]
        for a, b in zip(pts, pts[1:], strict=False):
            cum.append(cum[-1] + ((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5)
        places = []
        for frac in (0.0, 0.1, 0.33, 0.5, 0.8, 0.97, 1.0):
            x, y = escape.point_at(pts, cum, frac * cum[-1])
            for side in (0.0, 15.0, -60.0):
                places.append((x + side, y + side * 0.5))
        places.append((pts[0][0] - 50.0, pts[0][1] - 50.0))  # behind the start
        places.append((pts[-1][0] + 400.0, pts[-1][1]))  # far past the end
        cases = []
        for x, y in places:
            lat, lon = escape.from_local(x, y, lat0, lon0)
            lat, lon = round(lat, 7), round(lon, 7)
            cases.append({"lat": lat, "lon": lon, **escape.guide(line, lat, lon, minutes)})
        out.append({"cell": cell, "profile": prof, "kind": kind, "minutes": minutes,
                    "line": line_ix, "cases": cases})  # fmt: skip
    return out


def unroll_vectors(pack: dict) -> list[dict]:
    out = []
    for cell, rows in sorted(pack["cells"].items())[:5]:
        for prof, prof_rows in sorted(rows.items()):
            for row in prof_rows:
                out.append({"cell": cell, "profile": prof, "kind": row[0],
                            "line": [list(p) for p in rp.unroll(pack, row[5])]})  # fmt: skip
    return out


def _escape_points(pack: dict) -> list:
    """Every point of the guidance routes: the map slice covers them all."""
    return [p for r in escape_vectors(pack) for p in rp.unroll(pack, r["line"])]


def _escape_rules() -> dict:
    from relay import escape

    return {"R": escape.R, "off_route_m": escape.OFF_ROUTE_M, "arrived_m": escape.ARRIVED_M,
            "ahead_m": escape.AHEAD_M, "turn_deg": escape.TURN_DEG}  # fmt: skip


def gateway_vectors() -> dict:
    """Stage 40: the gateway phone signs and checks requests as delivery/gateway.py does."""
    from delivery import gateway

    key = hashlib.sha256(b"hazardlens test gateway key").digest()  # public seed: test only
    cases = []
    for method, path, time, body in [
        ("POST", "/gateway/outbox", 1796800000, b'{"max":5}'),
        ("POST", "/gateway/inbound", 1796800042,
         '{"from":"+919800000001","body":"मदत हवी","received_at":"2026-12-09T10:00:00Z"}'.encode()),
        ("GET", "/gateway/ping", 1796800100, b""),
    ]:  # fmt: skip
        cases.append({"method": method, "path": path, "time": time,
                      "body": body.decode("utf-8"),
                      "string": gateway.string_to_sign(method, path, time, body),
                      "sign": gateway.sign(key, method, path, time, body)})  # fmt: skip
    return {"key": key.hex(), "window": gateway.WINDOW, "cases": cases}


def build() -> dict:
    pack_key, alert_key = test_key("pack"), test_key("alert")
    packs = pack_vectors(pack_key, alert_key)
    alerts, _ = alert_vectors(alert_key, pack_key)
    return {
        "note": "Test-only keys from a public seed (scripts/android_vectors.py). Never trust them.",
        "canonical": canonical_cases(),
        "pack_trusted": {pack_keys.key_id(keys.public_raw(pack_key)): b64(pack_key)},
        "packs": packs,
        "alerts": alerts,
        "unroll": unroll_vectors(packs[0]["pack"]),
        "cells": cell_vectors(),
        "areas": area_vectors(alert_key, packs[0]["pack"]),
        "maps": map_vectors(pack_key, alert_key, _escape_points(packs[0]["pack"])),
        "escape": escape_vectors(packs[0]["pack"]),
        "escape_rules": _escape_rules(),
        "gateway": gateway_vectors(),
    }


def write_vectors(path: Path = OUT) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(build(), ensure_ascii=False, indent=1, sort_keys=True, default=str) + "\n"
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def alert_keys_trusted() -> dict[str, str]:
    """The public alert keys (hzd-) in the database: the ones the app checks alerts against."""
    from sqlalchemy import text

    from api.db import engine

    with engine.connect() as conn:
        rows = conn.execute(text("SELECT key_id, public_key FROM alert_keys")).fetchall()
    return {k: v for k, v in rows if k.startswith("hzd-")}


def write_app_keys(path: Path = APP_KEYS, alert_path: Path = APP_ALERT_KEYS) -> Path:
    """The two public trust stores the app ships: pack keys (hzp-) for route packs (Stage 35)
    and alert keys (hzd-) for alerts (Stage 37). Never the other way round, never a test key."""
    path.parent.mkdir(parents=True, exist_ok=True)
    body = {"note": "Public route pack keys (hzp-) the app trusts. Never alert keys.",
            "keys": pack_keys.trusted()}  # fmt: skip
    path.write_text(json.dumps(body, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    body = {"note": "Public alert keys (hzd-) the app trusts. Never route pack keys.",
            "keys": alert_keys_trusted()}  # fmt: skip
    alert_path.write_text(json.dumps(body, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m scripts.android_vectors", description=__doc__)
    parser.add_argument("--app-keys", action="store_true")
    args = parser.parse_args(argv)
    print(write_app_keys() if args.app_keys else write_vectors())
    return 0


if __name__ == "__main__":
    sys.exit(main())

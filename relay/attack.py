"""The relay under attack (Stage 21): fake, old and repeated packets, message by message.

A crowd in the relay scene (relay/coverage.py) receives a real orange flood alert, then its red
update, from the network at the western edge. They pass them on phone to phone with the rules
in relay/device.py; every hop takes 1 to 5 seconds. Real Ed25519 signatures are used: the
simulation makes its own signing key, and the phones trust only that key.

Some phones belong to an attacker. They pass nothing on (they drop genuine packets) and send:

    forged        a "cancel" with a made-up signature
    altered       the real update with its level changed to green, original signature kept
    own key       a well-formed cancel signed by the attacker's own key
    old           the first alert again, after the update has spread
    repeat        the update again, 20 times each, with its hop count reset to 0
    expired       a genuinely signed alert whose time has passed
    malformed     bytes that are not an alert at all

Passed when no phone accepts a fake (forged, altered, own key, expired, malformed), none
accepts an old or repeated message it already holds, and no phone transmits more than
RELAY_CAP times for the alert.

python -m relay.attack [--report FILE]
"""

import argparse
import base64
import heapq
import json
import os
import sys
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

import networkx as nx
import numpy as np
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from scipy.spatial import cKDTree

from alerts import keys
from api.schemas import Alert, Hazard, MessageType, Severity, Trust
from relay.coverage import scene
from relay.device import RELAY_CAP, Packet, Phone

FAKES = ("forged", "altered", "own key", "expired", "malformed")
START = datetime(2026, 7, 8, 10, 0, tzinfo=UTC)


def signed(private, **fields) -> dict:
    alert = Alert(**fields)
    body = alert.model_dump(mode="json")
    body["signature"] = keys.sign(private, body)
    return body


def messages(private, attacker_key) -> dict[str, dict]:
    kid = keys.key_id(keys.public_raw(private))
    base = dict(
        alert_id="flood-K-W-20260708-sim",
        key_id=kid,
        hazard=Hazard.FLOOD,
        ward_id="K-W",
        issued_at=START,
        expires_at=START + timedelta(hours=12),
        trust=Trust.HIGH,
        is_test=True,
    )
    first = signed(
        private, sequence=1, severity=Severity.ORANGE, action_code="FLOOD_AVOID_LOW_ROADS", **base
    )
    update = signed(
        private,
        sequence=2,
        message_type=MessageType.UPDATE,
        severity=Severity.RED,
        action_code="FLOOD_MOVE_UP",
        **base,
    )
    forged = {
        **update,
        "sequence": 3,
        "message_type": "cancel",
        "action_code": "ALL_CLEAR",
        "signature": base64.b64encode(os.urandom(64)).decode(),
    }
    altered = {**update, "severity": "green"}
    own_kid = keys.key_id(keys.public_raw(attacker_key))
    own = signed(
        attacker_key,
        **{**base, "key_id": own_kid},
        sequence=3,
        message_type=MessageType.CANCEL,
        severity=Severity.RED,
        action_code="ALL_CLEAR",
    )
    expired = signed(
        private,
        **{
            **base,
            "alert_id": "flood-K-W-20260601-old",
            "issued_at": START - timedelta(days=37),
            "expires_at": START - timedelta(days=36),
        },
        sequence=1,
        severity=Severity.RED,
        action_code="FLOOD_MOVE_UP",
    )
    return {
        "first": first,
        "update": update,
        "forged": forged,
        "altered": altered,
        "own key": own,
        "expired": expired,
        "malformed": {"alert": "all clear", "hops": 0},
    }


def run(spacing=10, adoption=0.2, range_m=50, hop_limit=16, attackers=5, seed=0) -> dict:
    rng = np.random.default_rng(seed)
    sc = scene(spacing, adoption, seed)
    graph = nx.Graph()
    graph.add_nodes_from(range(len(sc.positions)))
    graph.add_edges_from(cKDTree(sc.positions).query_pairs(range_m))
    private, attacker_key = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    trusted = {
        keys.key_id(keys.public_raw(private)): base64.b64encode(keys.public_raw(private)).decode()
    }
    msg = messages(private, attacker_key)

    seeds = set(int(s) for s in sc.seeds)
    honest = [n for n in graph if n not in seeds]
    bad = set(int(x) for x in rng.choice(honest, size=min(attackers, len(honest)), replace=False))
    phones = {n: Phone(n) for n in graph}
    events: list = []
    counter = 0

    def send(at: float, sender: int | None, packet: Packet, to=None):
        nonlocal counter
        for n in to if to is not None else graph.neighbors(sender):
            counter += 1
            heapq.heappush(events, (at + rng.uniform(1, 5), counter, n, packet))

    for s in seeds:  # the network reaches the edge
        send(0.0, None, Packet(msg["first"], 0, "genuine"), to=[s])
        send(300.0, None, Packet(msg["update"], 0, "genuine"), to=[s])
    for b in bad:  # the attacker's broadcasts
        send(30.0, b, Packet(msg["forged"], 0, "forged"))
        send(40.0, b, Packet(msg["own key"], 0, "own key"))
        send(50.0, b, Packet(msg["expired"], 0, "expired"))
        send(60.0, b, Packet(msg["malformed"], 0, "malformed"))
        send(400.0, b, Packet(msg["altered"], 0, "altered"))
        send(900.0, b, Packet(msg["first"], 0, "old"))
        for k in range(20):
            send(900.0 + 10 * k, b, Packet(msg["update"], 0, "repeat"))

    received, accepted = Counter(), Counter()
    reasons: dict[str, Counter] = defaultdict(Counter)
    transmissions, wrong_accepts = Counter(), []
    while events:
        t, _, n, packet = heapq.heappop(events)
        if n in bad:
            continue  # attackers drop what they get
        phone = phones[n]
        before = (
            phone.held.get(packet.body.get("alert_id"), 0) if isinstance(packet.body, dict) else 0
        )
        ok, why = phone.check(packet, trusted, START + timedelta(seconds=t))
        received[packet.kind] += 1
        reasons[packet.kind][why] += 1
        if ok:
            accepted[packet.kind] += 1
            fake = packet.kind in FAKES
            stale = packet.kind in ("old", "repeat") and packet.body["sequence"] <= before
            if fake or stale:
                wrong_accepts.append((packet.kind, n))
            if phone.will_relay(packet, hop_limit):
                transmissions[n] += 1
                send(t, n, packet.again(packet.hops + 1))

    good = [n for n in graph if n not in bad]
    have_update = sum(phones[n].held.get("flood-K-W-20260708-sim", 0) >= 2 for n in good)
    return {
        "setting": {
            "spacing": spacing,
            "adoption": adoption,
            "range": range_m,
            "hop_limit": hop_limit,
            "phones": len(graph),
            "attackers": len(bad),
            "seeds": len(seeds),
        },
        "received": dict(received),
        "accepted": dict(accepted),
        "reasons": {k: dict(v) for k, v in reasons.items()},
        "wrong_accepts": len(wrong_accepts),
        "fakes_accepted": sum(accepted[k] for k in FAKES),
        "max_transmissions": max(transmissions.values(), default=0),
        "transmissions": sum(transmissions.values()),
        "update_coverage": have_update / len(good) if good else 0.0,
        "relay_cap": RELAY_CAP,
    }


def report(r: dict) -> str:
    s = r["setting"]
    rows = ["| Packet | Delivered to phones | Accepted | Why dropped |", "|---|---|---|---|"]
    for kind in (
        "genuine",
        "forged",
        "altered",
        "own key",
        "expired",
        "malformed",
        "old",
        "repeat",
    ):
        reasons = {k: v for k, v in r["reasons"].get(kind, {}).items() if k != "accepted"}
        why = ", ".join(f"{k} {v}" for k, v in sorted(reasons.items(), key=lambda x: -x[1])) or "-"
        rows.append(
            f"| {kind} | {r['received'].get(kind, 0)} | {r['accepted'].get(kind, 0)} | {why} |"
        )
    passed = (
        r["fakes_accepted"] == 0 and r["wrong_accepts"] == 0 and r["max_transmissions"] <= RELAY_CAP
    )
    setting = (
        f"{s['phones']} phones with the app ({s['adoption']:.0%} of people {s['spacing']} m "
        f"apart), {s['range']} m range, hop limit {s['hop_limit']}, {s['seeds']} reached by the "
        f"network, {s['attackers']} attacker phones that drop everything genuine and send the "
        "packets below."
    )
    verdict = (
        f"**{'Passed' if passed else 'FAILED'}:** {r['fakes_accepted']} fake packets accepted, "
        f"{r['wrong_accepts']} old or repeated messages accepted by a phone that already held "
        f"them; the most any phone transmitted was {r['max_transmissions']} (cap {RELAY_CAP}), "
        f"{r['transmissions']} transmissions in all. The real update reached "
        f"{r['update_coverage']:.0%} of the honest phones despite the attackers."
    )
    return "\n".join([setting, "", *rows, "", verdict]) + "\n"


def black_holes(shares=(0.0, 0.05, 0.10, 0.25, 0.50), seeds=3) -> list[dict]:
    """The real update's reach when a share of app phones drop everything they get."""
    out = []
    for share in shares:
        reach, fakes = [], 0
        for seed in range(seeds):
            phones = len(scene(10, 0.2, seed).positions)
            r = run(attackers=int(round(share * phones)), seed=seed)
            reach.append(r["update_coverage"])
            fakes += r["fakes_accepted"] + r["wrong_accepts"]
        out.append({"share": share, "coverage": float(np.mean(reach)), "bad_accepts": fakes})
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--report", type=Path)
    parser.add_argument("--attackers", type=int, default=5)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--black-holes", action="store_true", help="vary the share of attackers")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    r = run(attackers=args.attackers, seed=args.seed)
    text = report(r)
    if args.black_holes:
        rows = black_holes()
        text += (
            "\n| Attacker phones (drop everything) | Honest phones reached by the update "
            "| Fake or stale accepted |\n|---|---|---|\n"
        )
        text += (
            "\n".join(
                f"| {x['share']:.0%} | {x['coverage']:.0%} | {x['bad_accepts']} |" for x in rows
            )
            + "\n"
        )
    print(text)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(text, "utf-8")
        (args.report.with_suffix(".json")).write_text(json.dumps(r, indent=1), "utf-8")
    passed = (
        r["fakes_accepted"] == 0 and r["wrong_accepts"] == 0 and r["max_transmissions"] <= RELAY_CAP
    )
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())

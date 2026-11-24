"""Stage 21: the offline relay accepts only genuine, new alert messages, relays each once, and
the coverage sweep counts hops correctly."""

import base64
from datetime import timedelta

import networkx as nx
import numpy as np
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from scipy.spatial import cKDTree

from alerts import keys
from api.schemas import Hazard, MessageType, Severity, Trust
from relay import attack, coverage
from relay.device import RELAY_CAP, Packet, Phone

NOW = attack.START + timedelta(minutes=5)


def _setup():
    private, other = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    trusted = {
        keys.key_id(keys.public_raw(private)): base64.b64encode(keys.public_raw(private)).decode()
    }
    return private, attack.messages(private, other), trusted


def test_a_phone_accepts_only_genuine_new_messages():
    _, msg, trusted = _setup()
    phone = Phone(1)
    assert phone.check(Packet(msg["first"], 0), trusted, NOW) == (True, "accepted")
    assert phone.check(Packet(msg["first"], 5), trusted, NOW) == (False, "repeat")
    assert phone.check(Packet(msg["update"], 3), trusted, NOW) == (True, "accepted")
    assert phone.check(Packet(msg["first"], 0), trusted, NOW) == (False, "old")
    assert phone.check(Packet(msg["forged"], 0), trusted, NOW) == (False, "bad signature")
    assert phone.check(Packet(msg["altered"], 0), trusted, NOW) == (False, "bad signature")
    assert phone.check(Packet(msg["own key"], 0), trusted, NOW) == (False, "unknown key")
    assert phone.check(Packet(msg["expired"], 0), trusted, NOW) == (False, "expired")
    assert phone.check(Packet(msg["malformed"], 0), trusted, NOW) == (False, "malformed")
    assert phone.held == {msg["first"]["alert_id"]: 2}


def test_a_cancel_ends_an_alert_for_good():
    private, msg, trusted = _setup()
    base = {
        k: msg["update"][k]
        for k in (
            "alert_id",
            "key_id",
            "hazard",
            "ward_id",
            "issued_at",
            "expires_at",
            "trust",
            "is_test",
        )
    }
    cancel = attack.signed(
        private,
        **base,
        sequence=3,
        message_type=MessageType.CANCEL,
        severity=Severity.RED,
        action_code="ALL_CLEAR",
    )
    phone = Phone(1)
    assert phone.check(Packet(cancel, 0), trusted, NOW)[0]
    late = attack.signed(
        private,
        **base,
        sequence=4,
        message_type=MessageType.UPDATE,
        severity=Severity.ORANGE,
        action_code="FLOOD_AVOID_LOW_ROADS",
    )
    assert phone.check(Packet(late, 0), trusted, NOW) == (False, "old")


def test_relaying_is_once_per_message_and_capped_per_alert():
    private, msg, trusted = _setup()
    phone = Phone(1)
    phone.check(Packet(msg["first"], 0), trusted, NOW)
    assert phone.will_relay(Packet(msg["first"], 0), hop_limit=16)
    assert not phone.will_relay(Packet(msg["first"], 0), hop_limit=16)  # hop reset changes nothing
    assert not Phone(2).will_relay(Packet(msg["first"], 16), hop_limit=16)  # hop hint
    many = Phone(3)
    sent = sum(
        many.will_relay(Packet({**msg["first"], "sequence": s}, 0), 99) for s in range(1, 10)
    )
    assert sent == RELAY_CAP


def test_hops_match_a_networkx_breadth_first_search():
    sc = coverage.scene(20, 0.4, seed=3)
    h = coverage.hops(sc, 50)
    g = nx.Graph()
    g.add_nodes_from(range(len(sc.positions)))
    g.add_edges_from(cKDTree(sc.positions).query_pairs(50))
    g.add_edges_from(("net", int(s)) for s in sc.seeds)
    expected = nx.single_source_shortest_path_length(g, "net")
    for node in range(len(sc.positions)):
        want = expected.get(node)
        assert (np.isinf(h[node]) and want is None) or h[node] == want - 1


def test_scenes_are_repeatable_and_seeded_from_the_west_edge():
    a, b = coverage.scene(10, 0.2, seed=1), coverage.scene(10, 0.2, seed=1)
    assert np.array_equal(a.positions, b.positions) and a.people == 2500
    assert len(a.seeds) and (a.positions[a.seeds, 0] < coverage.EDGE).all()
    s = coverage.summarise(np.array([0, 1, 2, np.inf]), limit=1)
    assert s["coverage"] == 0.5 and s["reached"] == 2 and np.isnan(s["hops_to_90"])


def test_coverage_rises_with_range_and_adoption():
    t = coverage.table(
        coverage.sweep(
            spacings=(10,), adoptions=(0.1, 0.4), ranges=(10, 100), limits=(999,), seeds=2
        )
    )
    cov = t.set_index(["adoption", "range"])["coverage"]
    assert cov[(0.4, 100)] > 0.95 > cov[(0.1, 10)]
    assert cov[(0.4, 100)] >= cov[(0.1, 100)]


def test_zero_fake_packets_accepted_under_attack():
    r = attack.run(spacing=20, adoption=0.4, range_m=50, hop_limit=16, attackers=8, seed=1)
    assert r["fakes_accepted"] == 0 and r["wrong_accepts"] == 0
    assert r["max_transmissions"] <= RELAY_CAP
    for kind in attack.FAKES:
        assert r["received"].get(kind, 0) > 0 and r["accepted"].get(kind, 0) == 0
    assert r["update_coverage"] > 0.9
    assert {"bad signature", "unknown key", "expired", "malformed"} <= {
        why for kind in attack.FAKES for why in r["reasons"][kind]
    }


def test_alert_fields_used_by_the_simulation_are_the_real_schema():
    private, msg, _ = _setup()
    assert (
        keys.verify(base64.b64encode(keys.public_raw(private)).decode(), msg["update"])
        and msg["update"]["hazard"] == Hazard.FLOOD.value
        and msg["update"]["trust"] == Trust.HIGH.value
    )

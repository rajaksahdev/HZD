"""Stage 43: the second plan's end-to-end run: its checks, its report and its guards. The run
itself is the demo step e2e2 (about 10 s); these tests need no database."""

import copy
import json
import socket

import httpx
import pytest

from scripts import e2e2

RESULT = {
    "story": {"day": "2025-08-19", "ward": "F-N"},
    "made": {"alerts": ["flood-F-N-20261209-abc123"], "devices": [], "subscribers": []},
    "total_seconds": 8.6,
    "finished": "2026-12-09T12:40:00+00:00",
    "models_untouched": True,
    "drill_report": "data/e2e2/drill-flood-F-N-20261209-abc123.md",
    "cell_risk": {
        "cells": 789,
        "orange_or_red": 461,
        "people_orange_or_red": 7209137,
        "ward_cells": 18,
        "ward_orange_or_red": 14,
        "labelled_cells": 237,
        "labelled_warned": 153,
        "by_level": {0: 1, 1: 2, 2: 3, 3: 4},
    },
    "hill": {
        "lake": e2e2.SIKKIM_LAKE,
        "path_km": 175.7,
        "corridor_cells": 281,
        "people": 52395,
        "chungthang": {"km": 70.67, "fast_h": 1.96, "slow_h": 7.85},
        "reported_h": 2.28,
        "inside": True,
    },
    "drill": {
        "alert_id": "flood-F-N-20261209-abc123",
        "severity": "red",
        "approved_by": "drill-operator",
        "run_id": "drill-20261209T124000",
        "is_test": True,
        "key_id": "hzd-x",
    },
    "delivery": {
        "counts": {"cap sent": 1, "fcm_topic sent": 1},
        "seconds": 0.07,
        "topics": ["hz-mumbai-test"],
        "payload_bytes": 2123,
        "languages": ["en", "hi", "mr"],
    },
    "phones": {
        "in F-N": {"cell": "88608b19b3fffff", "check": "accepted", "action": "ring", "ms": 0.4},
        "in K-W": {
            "cell": "88608b0865fffff",
            "check": "accepted",
            "action": "elsewhere",
            "ms": 0.2,
        },
        "forged": "bad signature",
    },
    "way_out": {
        "route_pack": {"sequence": 2, "check": "accepted"},
        "map_pack": {"sequence": 1, "check": "accepted"},
        "cell": "88608b19b3fffff",
        "kind": "shelter",
        "place": "Sion Municipality school",
        "category": "school",
        "km": 0.45,
        "minutes": 6,
        "flagged_m": 0,
        "points": 30,
        "guidance": {
            "start": {"state": "on_route", "left_m": 471.8, "left_min": 6.0},
            "midway": {"state": "on_route", "left_m": 278.4, "left_min": 3.5},
            "off_route": {"state": "off_route", "off_m": 160.0},
            "end": {"state": "arrived", "left_m": 0.0},
        },
    },
    "checkins": {"receipt_stored": True, "help_status": 1, "backup_hint": "+91 •••••• 0431"},
    "fallback": {
        "at_2m50s": 0,
        "at_3m05s": 1,
        "texts": 1,
        "to_backup": True,
        "body": "चाचणी संदेश. रेड अलर्ट",
    },
    "reply": {
        "verdict": "help",
        "alert_id": "flood-F-N-20261209-abc123",
        "status_id": 2,
        "confirmation": "TEST HazardLens: 112",
    },
    "console": {
        "checkins": {"phones": 2, "confirmed": 1, "help": 2, "sms_fallbacks": 1},
        "calls_for_help": 2,
        "sources": ["app", "sms"],
        "hints": ["+91 •••••• 0431", "app"],
        "full_number_shown": False,
    },
    "all_clear": {
        "sequence": 2,
        "phone": "accepted, clear",
        "delivery": {},
        "sms_follow": 1,
        "sms_taken": 1,
    },
    "steps": [
        {"step": n, "stage": "x", "story_at": None, "done": ["ok"], "seconds": 0.1}
        for n in ("cell risk", "hill countdown", "drill alert", "all clear")
    ],
}


def test_a_complete_run_has_no_problems_and_renders():
    assert e2e2.problems(RESULT) == []
    text = e2e2.markdown(RESULT, [])
    assert "**Status: met.**" in text
    assert "inside" in text and "ring" in text and "elsewhere" in text and "bad signature" in text
    assert "चाचणी संदेश" in text and "+91 •••••• 0431" in text
    assert e2e2.BACKUP not in text  # the full test number is never in the report


@pytest.mark.parametrize(
    "path, value, problem",
    [
        (("drill", "approved_by"), "a-person", "approved by the drill operator"),
        (("drill", "is_test"), False, "approved by the drill operator"),
        (("drill", "run_id"), "run-2025", "no drill run"),
        (("delivery", "topics"), [], "region's topic"),
        (("phones", "in F-N"), {"action": "notify"}, "did not ring"),
        (("phones", "in K-W"), {"action": "ring"}, "did not keep quiet"),
        (("phones", "forged"), "accepted", "changed message was not refused"),
        (("way_out", "map_pack"), {"check": "expired"}, "failed the phone's check"),
        (("fallback", "at_2m50s"), 1, "exactly once, after 3 minutes"),
        (("fallback", "at_3m05s"), 2, "exactly once, after 3 minutes"),
        (("reply", "verdict"), "safe", "read as help"),
        (("console", "full_number_shown"), True, "masked numbers"),
        (("all_clear", "sms_taken"), 0, "follow by SMS"),
    ],
)
def test_each_missing_link_is_named(path, value, problem):
    broken = copy.deepcopy(RESULT)
    broken[path[0]][path[1]] = value
    assert any(problem in p for p in e2e2.problems(broken)), e2e2.problems(broken)


def test_a_changed_model_file_is_a_problem():
    broken = dict(RESULT, models_untouched=False)
    assert "a model file changed" in e2e2.problems(broken)


def test_the_run_refuses_while_the_real_sms_bridge_listens(monkeypatch, tmp_path):
    monkeypatch.setattr(e2e2, "OUT", tmp_path)  # should the guard ever fail, nothing real moves
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(16)
    try:
        monkeypatch.setattr(e2e2, "BRIDGE", server.getsockname())
        assert e2e2.bridge_running()
        with pytest.raises(SystemExit, match="SMS bridge is running"):
            e2e2.run()
    finally:
        server.close()
    assert not e2e2.bridge_running()


def test_the_latest_pack_is_the_highest_sequence(tmp_path):
    for name in ("mumbai_1.json.gz", "mumbai_10.json.gz", "mumbai_2.json.gz", "sikkim_3.json.gz"):
        (tmp_path / name).write_bytes(b"")
    assert e2e2.latest_pack(tmp_path, "mumbai").name == "mumbai_10.json.gz"
    with pytest.raises(SystemExit, match="no pack for wayanad"):
        e2e2.latest_pack(tmp_path, "wayanad")


def test_the_phones_use_the_keys_the_app_ships():
    alert, pack = e2e2.app_keys("alert_keys.json"), e2e2.app_keys("pack_keys.json")
    assert alert and all(k.startswith("hzd-") for k in alert)
    assert pack and all(k.startswith("hzp-") for k in pack)


def test_the_firebase_stand_in_keeps_what_would_reach_the_phones():
    fb = e2e2.StandInFirebase()
    r = httpx.Client(transport=httpx.MockTransport(fb)).post(
        "https://fcm.googleapis.com/v1/x",
        json={"message": {"topic": "hz-mumbai-test", "data": {"alert": "{}"}}},
    )
    assert r.status_code == 200 and fb.messages == [
        {"topic": "hz-mumbai-test", "data": {"alert": "{}"}}
    ]


def test_cleanup_reads_the_ids_written_as_they_were_made(tmp_path, monkeypatch):
    monkeypatch.setattr(e2e2, "OUT", tmp_path)
    (tmp_path / "made.json").write_text(
        json.dumps({"alerts": ["a1"], "devices": ["d1"], "subscribers": ["s1"], "inbox": [7]})
    )
    seen = []

    class Conn:
        def execute(self, sql, params):
            seen.append((str(sql), params))

    class Engine:
        def begin(self):
            class Ctx:
                def __enter__(self_):
                    return Conn()

                def __exit__(self_, *a):
                    return False

            return Ctx()

    e2e2.cleanup(Engine())
    tables = [s.split()[2] for s, _ in seen]
    assert tables[-1] == "subscribers" and "alert_messages" in tables
    assert {"a": ["a1"]} in [p for _, p in seen]
    (tmp_path / "made.json").unlink()
    seen.clear()
    e2e2.cleanup(Engine())
    assert seen == []  # nothing remembered, nothing removed

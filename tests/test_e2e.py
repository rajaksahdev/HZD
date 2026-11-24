"""Stage 23: the end-to-end run's checks, its sandbox and its report. The run itself is the
demo step e2e (about 3.5 minutes); these tests need no database."""

import copy
from datetime import UTC, datetime

import pytest

from alerts import operators
from scripts import e2e, e2e_report

RESULT = {
    "day": "2025-08-19",
    "ward": "F-N",
    "started": "2026-11-24T05:12:00+00:00",
    "total_seconds": 201.6,
    "forecast": {
        "run_id": e2e.RUN_ID,
        "model": "flood_xgb v1",
        "levels": {"red": 24},
        "ward_probability": 0.97,
        "ward_trust": "high",
    },
    "alerts": {"sent_at_once": 0, "waiting": 24, "reasons": ["red alert"]},
    "approve": {
        "alert_id": "flood-F-N-20250819-abc123",
        "rejected_others": 23,
        "delivery": {"cap sent": 1, "sms sent": 1, "webpush sent": 1},
        "delivery_seconds": 0.3,
        "reach": {
            "reached": 2,
            "subscribers": 2,
            "cap_feed": True,
            "channels": {"sms": {"reached": 1, "subscribers": 1}},
        },
    },
    "received": {
        "sms": {"language": "mr", "text": "चाचणी संदेश", "to": "+91 •••• 0301"},
        "push": [{"lang": "hi", "title": "TEST", "body": "x", "vapid": True}],
    },
    "language": {"audio_seconds_to_make": 4.0},
    "reports": {"ids": ["a", "b", "c"], "scores": {"a": 0.8}, "photo_metadata_tags_left": [0]},
    "cycle": {
        "new_labels": 1,
        "compare": {"brier": 0.001},
        "drift": {"rain_today_mm": 0.1},
        "current": {"hits": 16, "brier": 0.0027},
        "candidate": {"hits": 16, "brier": 0.0027},
        "verdict": "keep current",
        "reasons": ["not lower"],
    },
    "update": {
        "sandbox_versions": [1, 2],
        "model_before": "flood_xgb v1",
        "model_after": "flood_xgb v2",
        "ward_before": 0.97,
        "ward_after": 0.97,
        "wards_changed": 0,
    },
    "steps": [
        {"step": n, "stage": "x", "story_at": None, "done": ["ok"], "seconds": 1.0}
        for n in ("forecast", "alert rules", "operator approves", "feedback cycle")
    ],
}


def test_a_complete_run_has_no_problems_and_renders():
    assert e2e.problems(RESULT) == []
    text = e2e_report.markdown(RESULT, [])
    assert "**Status: met.**" in text and "चाचणी संदेश" in text and "keep current" in text


@pytest.mark.parametrize(
    "path, value, problem",
    [
        (("received", "sms"), None, "no SMS in mr"),
        (("received", "push"), [], "no web push in hi received"),
        (("approve", "reach"), {"cap_feed": False}, "the alert is not in the CAP feed"),
        (("reports", "photo_metadata_tags_left"), [3], "photo metadata kept"),
        (("cycle", "new_labels"), 0, "the reports did not become labels"),
        (("update", "sandbox_versions"), [1], "no new model version in the sandbox"),
    ],
)
def test_each_missing_link_is_named(path, value, problem):
    broken = copy.deepcopy(RESULT)
    broken[path[0]][path[1]] = value
    assert problem in e2e.problems(broken)


def test_authenticator_codes_are_each_newer_than_the_last():
    secret = operators.new_secret()
    app = e2e.Authenticator(secret)
    last = 0
    for _ in range(3):  # three codes are available at once: steps now-1, now, now+1
        step = operators.matching_step(secret, app.code(), datetime.now(UTC), after=last)
        assert step is not None and step > last
        last = step


def test_sandbox_swaps_the_model_registry_and_cycles_and_puts_them_back(tmp_path):
    from feedback import cycle
    from models import flood, registry

    if not flood.MODEL_PATH.exists():
        pytest.skip("no trained flood model")
    before = (flood.MODEL_PATH, flood.META_PATH, registry.MODELS_DIR, registry.STORE, cycle.CYCLES)
    with e2e.sandbox(tmp_path / "box") as box:
        assert flood.MODEL_PATH == box / "models" / before[0].name
        assert flood.MODEL_PATH.read_bytes() == before[0].read_bytes()
        assert registry.files_of("flood")[0].parent == box / "models"
        assert registry.STORE == box / "mlflow" and cycle.CYCLES == box / "feedback"
        flood.META_PATH.write_text("{}", encoding="utf-8")  # changes stay in the box
    after = (flood.MODEL_PATH, flood.META_PATH, registry.MODELS_DIR, registry.STORE, cycle.CYCLES)
    assert after == before
    assert before[1].read_text(encoding="utf-8") != "{}"

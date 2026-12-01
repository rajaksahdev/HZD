"""BMC hotspot list (Stage 24): stored once with a checksum, bad rows dropped, no network."""

import dataclasses
import json
from datetime import date
from pathlib import Path

import pytest
import requests

from pipelines import store
from pipelines.sources import bmc_hotspots

SAMPLE = Path(__file__).parent / "fixtures" / "bmc_hotspots" / "sample.csv"


@pytest.fixture
def offline(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "settings", dataclasses.replace(store.settings, data_dir=tmp_path))

    def no_network(*a, **k):
        raise AssertionError("network used in a test")

    monkeypatch.setattr(requests, "get", no_network)
    resp = type("R", (), {"content": SAMPLE.read_bytes()})
    monkeypatch.setattr(store, "http_get", lambda url, **k: resp)
    return tmp_path


def test_fetch_stores_raw_once_with_checksum(offline):
    path = bmc_hotspots.fetch(date(2025, 9, 30))
    assert path.read_bytes() == SAMPLE.read_bytes()
    line = json.loads((offline / "raw" / "manifest.jsonl").read_text().splitlines()[0])
    assert line["sha256"] == store.sha256(path)
    assert bmc_hotspots.fetch(date(2025, 9, 30)) is None


def test_bad_rows_dropped_with_reason():
    good, bad = bmc_hotspots.parse(SAMPLE.read_bytes())
    assert len(good) == 3
    assert {h.ward_id for h in good} == {"F-S", "K-W", "H-W"}
    assert len(bad) == 1 and "line 5" in bad[0]

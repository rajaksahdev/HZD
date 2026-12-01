"""Offline tests for the BMC waterlogging hotspot source. No network or database needed."""

import json
from datetime import UTC, date, datetime

import geopandas as gpd
import pytest
from shapely.geometry import box

from api.config import Settings
from pipelines import store
from pipelines.sources import bmc_hotspots as hs

TODAY = date(2026, 12, 1)
NOW = datetime(2026, 12, 1, 6, 0, tzinfo=UTC)

# The 2025 sample BMC's Disaster Management Cell sent (bmc_hotspots_sample.csv).
SAMPLE = b"""spot_id,ward,location,latitude,longitude,times_flooded_2025,last_flooded,remarks
WL-001,F-S,Hindmata junction,19.0036,72.8424,6,2025-08-19,pumps deployed
WL-002,F-N,Kings Circle (Sion),19.0270,72.8570,5,2025-08-19,
WL-003,H-W,Milan Subway,19.0889,72.8389,4,2025-08-18,subway closed 3 times
WL-004,K-W,Andheri Subway,19.1197,72.8462,7,2025-08-19,subway closed
WL-005,L,LBS Marg Kurla,19.0726,72.8826,3,2025-07-07,
WL-006,P-N,Malad Subway,19.1860,72.8485,4,2025-08-19,
WL-007,R-N,Dahisar Subway,19.2502,72.8597,2,2025-06-16,
WL-008,Z,Swargate (wrong file),18.5018,73.8636,1,2025-07-25,not in Mumbai
"""


@pytest.fixture
def tmp_data(tmp_path, monkeypatch):
    fake = Settings("unused", "unused", (72.70, 18.85, 73.10, 19.35), tmp_path)
    for module in (store, hs):
        monkeypatch.setattr(module, "settings", fake)
    return tmp_path


def fake_wards() -> gpd.GeoDataFrame:
    """Boxes standing in for ward polygons around the sample points. K-E sits where the
    sample puts Andheri Subway, to exercise the ward mismatch warning."""
    boxes = {
        "F-S": box(72.83, 18.99, 72.85, 19.01),
        "F-N": box(72.85, 19.02, 72.87, 19.04),
        "H-W": box(72.83, 19.08, 72.845, 19.10),
        "K-E": box(72.84, 19.11, 72.85, 19.13),
        "L": box(72.87, 19.06, 72.89, 19.08),
        "P-N": box(72.84, 19.18, 72.86, 19.20),
        "R-N": box(72.85, 19.24, 72.87, 19.26),
    }
    return gpd.GeoDataFrame({"ward_id": list(boxes)}, geometry=list(boxes.values()), crs=4326)


def test_sample_keeps_mumbai_spots_and_rejects_the_pune_row(tmp_data):
    result = hs.check(SAMPLE, today=TODAY)
    assert result.season == 2025
    assert result.spots["spot_id"].tolist() == [f"WL-00{i}" for i in range(1, 8)]
    assert len(result.rejected) == 1 and "WL-008" in result.rejected[0]
    assert "outside the Mumbai pilot area" in result.rejected[0]
    assert not result.wards_checked
    first = result.spots.iloc[0]
    assert (first["lat"], first["lon"], first["times_flooded"]) == (19.0036, 72.8424, 6)


def test_ward_polygons_fill_ward_at_point_and_warn_on_mismatch(tmp_data):
    result = hs.check(SAMPLE, fake_wards(), today=TODAY)
    andheri = result.spots.set_index("spot_id").loc["WL-004"]
    assert (andheri["ward_id"], andheri["ward_at_point"]) == ("K-W", "K-E")
    assert any("WL-004" in w and "ward K-E" in w for w in result.warnings)
    assert result.spots.set_index("spot_id").loc["WL-001", "ward_at_point"] == "F-S"


def test_point_in_no_ward_is_rejected(tmp_data):
    wards = fake_wards()
    result = hs.check(SAMPLE, wards[wards["ward_id"] != "R-N"], today=TODAY)
    assert "WL-007" not in result.spots["spot_id"].tolist()
    assert any("WL-007" in r and "none of the 24 wards" in r for r in result.rejected)


def test_season_comes_from_the_column_name_and_headers_are_forgiving(tmp_data):
    content = (  # Excel style: byte-order mark, CRLF, a blank row at the end
        b"\xef\xbb\xbfSpot ID,Ward,Location,Latitude,Longitude,Times Flooded 2026,Last Flooded,"
        b"Remarks\r\n"
        b"WL-101,f/s,Hindmata,19.0036,72.8424,2,2026-07-01,\r\n"
        b",,,,,,,\r\n"
    )
    result = hs.check(content, today=TODAY)
    assert result.season == 2026
    assert result.spots[["spot_id", "ward_id"]].values.tolist() == [["WL-101", "F-S"]]


@pytest.mark.parametrize(
    "row, reason",
    [
        ("WL-1,F-S,X,19.0,72.84,2,2025-07-01", "spot_id repeats"),
        ("WL-2,F-S,X,north,72.84,2,2025-07-01", "must be numbers"),
        ("WL-2,F-S,X,19.0,72.84,two,2025-07-01", "whole number"),
        ("WL-2,F-S,X,19.0,72.84,2,2024-07-01", "not in the 2025 season"),
        ("WL-2,F-S,X,19.0,72.84,2,01/07/2025", "not YYYY-MM-DD"),
        ("WL-2,F-S,,19.0,72.84,2,2025-07-01", "location is empty"),
    ],
)
def test_bad_rows_are_rejected_with_a_reason(tmp_data, row, reason):
    header = "spot_id,ward,location,latitude,longitude,times_flooded_2025,last_flooded\n"
    content = (header + "WL-1,F-S,Hindmata,19.0,72.84,2,2025-07-01\n" + row + "\n").encode()
    result = hs.check(content, today=TODAY)
    assert result.spots["spot_id"].tolist() == ["WL-1"]
    assert len(result.rejected) == 1 and reason in result.rejected[0]


@pytest.mark.parametrize(
    "content, message",
    [
        (b"", "empty"),
        (b"<!DOCTYPE html><html><body>Logon</body></html>", "HTML page"),
        (b"spot_id,ward,location,latitude,longitude,last_flooded\n", "times_flooded_YYYY"),
        (b"spot_id,ward,location,latitude,last_flooded,times_flooded_2025\n", "longitude"),
        (b"spot_id,ward,location,latitude,longitude,times_flooded_2025,last_flooded\n", "no rows"),
    ],
)
def test_files_that_are_not_hotspot_lists_are_refused(tmp_data, content, message):
    with pytest.raises(hs.NotAHotspotFile, match=message):
        hs.check(content, today=TODAY)


def test_ingest_stores_raw_once_and_writes_the_clean_list(tmp_data):
    result = hs.ingest(SAMPLE, hs.URL, now=NOW)
    raw = tmp_data / "raw" / "bmc_hotspots" / "2026" / "12" / "01"
    files = list(raw.glob("*.csv"))
    assert [f.name for f in files] == ["waterlogging_hotspots_2025_20261201T060000Z.csv"]
    assert files[0].read_bytes() == SAMPLE  # raw is stored exactly as received
    entry = json.loads((tmp_data / "raw" / store.MANIFEST).read_text().splitlines()[0])
    assert entry["source"] == "bmc_hotspots" and entry["url"] == hs.URL

    hs.ingest(SAMPLE, hs.URL, now=NOW.replace(hour=7))  # same bytes next pull: not stored again
    assert len(list((tmp_data / "raw" / "bmc_hotspots").rglob("*.csv"))) == 1

    assert hs.seasons() == [2025]
    clean = hs.spots()
    assert len(clean) == len(result.spots) == 7
    assert clean.columns.tolist() == hs.CLEAN_COLUMNS
    assert clean.loc[clean["spot_id"] == "WL-002", "remarks"].item() == ""
    qc = (tmp_data / "processed" / "qc_log.jsonl").read_text().splitlines()
    assert any("WL-008" in json.loads(line)["message"] for line in qc)


def test_a_refused_download_writes_nothing(tmp_data):
    with pytest.raises(hs.NotAHotspotFile):
        hs.ingest(b"<html>Session expired</html>", hs.URL, now=NOW)
    assert not (tmp_data / "raw").exists() and not (tmp_data / "processed").exists()


def test_newest_season_is_the_default(tmp_data):
    hs.ingest(SAMPLE, hs.URL, now=NOW)
    newer = SAMPLE.replace(b"_2025", b"_2026").replace(b"2025-", b"2026-")
    hs.ingest(newer, hs.URL, now=NOW)
    assert hs.seasons() == [2025, 2026]
    assert set(hs.spots()["season"]) == {2026}
    assert set(hs.spots(2025)["season"]) == {2025}


def test_no_list_stored_gives_an_empty_table(tmp_data):
    assert hs.spots().empty and hs.spots().columns.tolist() == hs.CLEAN_COLUMNS

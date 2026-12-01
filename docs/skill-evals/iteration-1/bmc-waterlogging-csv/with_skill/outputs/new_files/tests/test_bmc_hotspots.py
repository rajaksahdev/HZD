"""BMC waterlogging hotspot list. Offline: the fixture is three rows of the 2025 list BMC sent,
values as they were (WL-008 is the Pune row that came with it)."""

import dataclasses
import json
from datetime import date
from pathlib import Path

import pytest
import requests

from api.schemas import WaterloggingSpot
from pipelines import store
from pipelines.sources import bmc_hotspots as hs

FIXTURE = Path(__file__).parent / "fixtures" / "bmc_hotspots" / "hotspots_2025.csv"
CSV = FIXTURE.read_bytes()
HEADER = b"spot_id,ward,location,latitude,longitude,times_flooded_2025,last_flooded,remarks\n"


class FakeResponse:
    def __init__(self, content: bytes, status: int = 200):
        self.content = content
        self.status_code = status
        self.url = hs.URL


@pytest.fixture
def offline(monkeypatch, tmp_path):
    """Data folder in tmp_path, no network. Returns the list of URLs requested; set
    offline.body / offline.status to change what the fake server sends."""
    monkeypatch.setattr(store, "settings", dataclasses.replace(store.settings, data_dir=tmp_path))

    def no_network(*args, **kwargs):
        raise AssertionError("tried to reach the network")

    monkeypatch.setattr(requests, "get", no_network)

    class Server:
        body = CSV
        status = 200
        calls: list[str] = []

        def get(self, url, *args, **kwargs):
            self.calls.append(url)
            if self.status != 200:
                resp = requests.Response()
                resp.status_code = self.status
                raise requests.HTTPError(f"{self.status} from {url}", response=resp)
            return FakeResponse(self.body)

    server = Server()
    server.calls = []
    monkeypatch.setattr(store, "http_get", server.get)
    return server


def manifest(tmp_path) -> list[dict]:
    path = tmp_path / "raw" / store.MANIFEST
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def test_fetch_writes_one_raw_file_and_its_checksum(offline, tmp_path):
    new = hs.fetch(date(2026, 6, 1))
    assert len(new) == 1
    assert new[0].read_bytes() == CSV
    assert new[0].parent == tmp_path / "raw" / "bmc_hotspots" / "2026" / "06" / "01"
    [entry] = manifest(tmp_path)
    assert entry["source"] == "bmc_hotspots"
    assert entry["url"] == hs.URL
    assert entry["sha256"] == store.sha256(new[0])
    assert entry["bytes"] == len(CSV)


def test_second_fetch_downloads_nothing_and_keeps_the_file(offline, tmp_path):
    [first] = hs.fetch(date(2026, 6, 1))
    assert hs.fetch(date(2026, 6, 1)) == []
    assert len(offline.calls) == 1  # same day: not even asked
    assert hs.fetch(date(2026, 6, 2)) == []  # next day, same bytes: nothing stored
    assert first.read_bytes() == CSV
    assert len(manifest(tmp_path)) == 1


def test_a_changed_list_is_a_new_file_and_the_old_one_stays(offline, tmp_path):
    [first] = hs.fetch(date(2026, 6, 1))
    offline.body = CSV + b"WL-009,A,Colaba Causeway,18.9067,72.8147,1,2025-07-01,\n"
    [second] = hs.fetch(date(2026, 6, 1), force=True)
    assert second != first and first.read_bytes() == CSV
    assert hs.load().raw_file == second.relative_to(tmp_path / "raw").as_posix()
    assert len(manifest(tmp_path)) == 2


@pytest.mark.parametrize(("status", "body"), [(404, b""), (410, b""), (200, b""), (200, b" \n")])
def test_not_published_is_no_data(offline, tmp_path, status, body):
    offline.status, offline.body = status, body
    assert hs.fetch(date(2026, 6, 1)) == []
    assert hs.load() is None
    assert manifest(tmp_path) == []


def test_an_html_page_is_refused_not_stored(offline, tmp_path):
    offline.body = b"<html><body>Please log on to the BMC portal</body></html>"
    with pytest.raises(ValueError, match="did not return a hotspot CSV"):
        hs.fetch(date(2026, 6, 1))
    assert hs.copies() == [] and manifest(tmp_path) == []


def test_load_gives_spots_with_season_wards_and_dates(offline, tmp_path):
    hs.fetch(date(2026, 6, 1))
    hl = hs.load()
    assert hl.season == 2025
    assert [s.spot_id for s in hl.spots] == ["WL-001", "WL-002"]
    first, second = hl.spots
    assert first == WaterloggingSpot(
        spot_id="WL-001", ward_id="F-S", location="Hindmata junction", lat=19.0036,
        lon=72.8424, season=2025, times_flooded=6, last_flooded=date(2025, 8, 19),
        remarks="pumps deployed", raw_file=hl.raw_file,
    )  # fmt: skip
    assert second.remarks is None  # empty in the file
    assert hl.raw_file.startswith("bmc_hotspots/2026/06/01/hotspots_")
    assert WaterloggingSpot.model_validate_json(first.model_dump_json()) == first


def test_the_row_from_pune_is_rejected_with_its_reasons(offline):
    hl = hs.parse(CSV, "x.csv")
    [bad] = hl.rejected
    assert (bad.line, bad.spot_id) == (4, "WL-008")
    assert "ward 'Z' is not one of the 24 BMC wards" in bad.reason
    assert "outside the pilot box" in bad.reason


def row(**over) -> bytes:
    base = dict(spot_id="WL-010", ward="K-W", location="Andheri Subway", latitude="19.1197",
                longitude="72.8462", times="7", last="2025-08-19", remarks="")  # fmt: skip
    v = base | over
    line = ",".join(v[k] for k in ("spot_id", "ward", "location", "latitude", "longitude",
                                   "times", "last", "remarks"))  # fmt: skip
    return (line + "\n").encode()


@pytest.mark.parametrize(
    ("over", "reason"),
    [
        ({"latitude": "18.5018", "longitude": "73.8636"}, "outside the pilot box"),
        ({"ward": "Z"}, "not one of the 24 BMC wards"),
        ({"times": "-1"}, "times_flooded"),
        ({"times": "400"}, "times_flooded"),
        ({"latitude": "abc"}, "lat"),
        ({"last": "2026-07-01"}, "after the season"),
        ({"last": "2024-07-01"}, "earlier year"),
        ({"last": "19/08/2025"}, "last_flooded"),
        ({"spot_id": ""}, "spot_id"),
        ({"location": "Andheri, subway"}, "more fields than the header"),
    ],
)
def test_impossible_rows_are_dropped_not_fixed(offline, over, reason):
    hl = hs.parse(HEADER + row() + row(**over), "x.csv")
    assert [s.spot_id for s in hl.spots] == ["WL-010"]
    [bad] = hl.rejected
    assert bad.line == 3 and reason in bad.reason


def test_repeated_spot_id_keeps_the_first(offline):
    hl = hs.parse(HEADER + row() + row(location="Andheri East"), "x.csv")
    assert [s.location for s in hl.spots] == ["Andheri Subway"]
    assert hl.rejected[0].reason == "spot_id repeated"


def test_slash_ward_names_and_a_dry_spot(offline):
    hl = hs.parse(HEADER + row(ward="k/w", times="0", last="2024-07-01"), "x.csv")
    [spot] = hl.spots
    assert spot.ward_id == "K-W" and spot.times_flooded == 0  # dry in 2025, last wet in 2024


def test_next_season_reads_the_year_from_the_header(offline):
    content = CSV.replace(b"times_flooded_2025", b"times_flooded_2026").replace(b"2025-", b"2026-")
    hl = hs.parse(content, "x.csv")
    assert hl.season == 2026 and len(hl.spots) == 2


def test_a_changed_header_stops_the_run(offline):
    with pytest.raises(ValueError, match="times_flooded_<YEAR>"):
        hs.parse(CSV.replace(b"times_flooded_2025", b"count"), "x.csv")
    with pytest.raises(ValueError, match="latitude"):
        hs.parse(CSV.replace(b"latitude", b"lat"), "x.csv")


def test_excel_bom_is_read(offline):
    assert len(hs.parse(b"\xef\xbb\xbf" + CSV, "x.csv").spots) == 2


def test_a_copy_by_email_is_stored_once(offline, tmp_path):
    [path] = hs.add_file(FIXTURE)
    assert path.name.endswith("_email.csv") and path.read_bytes() == CSV
    [entry] = manifest(tmp_path)
    assert entry["url"].startswith("email from BMC") and entry["sha256"] == store.sha256(path)
    assert hs.add_file(FIXTURE) == []
    assert hs.fetch() == []  # the portal serves the same bytes: nothing new
    assert offline.calls == [hs.URL]


def test_command_line_list(offline, capsys):
    assert hs.main(["--file", str(FIXTURE)]) == 0
    assert hs.main(["--list"]) == 0
    out = capsys.readouterr().out
    assert "season 2025, 2 spots kept, 1 rejected" in out
    assert "WL-001" in out and "rejected line 4 (WL-008)" in out

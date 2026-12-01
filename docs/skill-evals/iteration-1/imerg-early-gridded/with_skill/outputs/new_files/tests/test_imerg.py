"""Offline tests for IMERG Early Run daily rain. No network, no Earthdata account.

The fixtures in tests/fixtures/imerg are synthetic (see make_fixture.py there).
"""

import json
import shutil
from datetime import UTC, date, datetime
from pathlib import Path

import netCDF4
import numpy as np
import pytest
import requests
import xarray as xr

from api.config import Settings
from pipelines import grid, qc, run, store
from pipelines.sources import SOURCES, imerg

DAY = date(2025, 7, 20)
FIXTURES = Path(__file__).parent / "fixtures" / "imerg"
GRANULE = "3B-DAY-E.MS.MRG.3IMERG.20250720-S000000-E235959.V07B.nc4"
NC = FIXTURES / GRANULE.replace(".nc4", ".pilot.nc4")
CMR = FIXTURES / "cmr_granules.json"
USER, PASSWORD = "test-user", "not-a-real-password"


class FakeResponse:
    def __init__(self, content=b"", status=200, url="", payload=None):
        self.content, self.status_code, self.url, self.payload = content, status, url, payload

    def json(self):
        return self.payload

    def raise_for_status(self):
        pass


class FakeNet:
    """Stands in for store.http_get: CMR answers from the fixture, OPeNDAP with the crop."""

    def __init__(self, cmr=None, data=None, status=200):
        self.cmr = json.loads(CMR.read_text()) if cmr is None else cmr
        self.data = NC.read_bytes() if data is None else data
        self.status = status
        self.calls = []

    def __call__(self, url, params=None, retries=4, timeout=60, session=None):
        self.calls.append((url, params, session))
        if url == imerg.CMR_URL:
            assert session is None  # the search is public: no login sent
            return FakeResponse(payload=self.cmr, url=url)
        assert isinstance(session, imerg.EarthdataSession)
        if self.status != 200:
            resp = FakeResponse(status=self.status, url=url)
            raise requests.HTTPError(f"{self.status} from {url}", response=resp)
        return FakeResponse(content=self.data, url=url)


@pytest.fixture
def offline(tmp_path, monkeypatch):
    fake = Settings("unused", "unused", (72.70, 18.85, 73.10, 19.35), tmp_path)
    for module in (store, grid, qc, imerg):
        monkeypatch.setattr(module, "settings", fake)
    monkeypatch.setenv("EARTHDATA_USERNAME", USER)
    monkeypatch.setenv("EARTHDATA_PASSWORD", PASSWORD)

    def no_network(*args, **kwargs):
        raise AssertionError("a test tried to use the network")

    monkeypatch.setattr(requests.Session, "request", no_network)
    net = FakeNet()
    monkeypatch.setattr(store, "http_get", net)
    return net


def place_raw(tmp_path, edit=None) -> Path:
    """Put the fixture in the raw zone as fetch would, optionally changed by edit(nc)."""
    path = store.raw_dir("imerg", DAY) / GRANULE.replace(".nc4", ".pilot.20250721T060000Z.nc4")
    path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(NC, path)
    if edit:
        with netCDF4.Dataset(path, "a") as nc:
            edit(nc)
    return path


def test_registered_with_a_qc_spec():
    assert SOURCES["imerg"] is imerg
    assert qc.SPECS["imerg"].variables["precipitation"].units == "mm"


def test_fetch_writes_one_raw_file_and_one_manifest_line(offline, tmp_path):
    files = imerg.fetch(DAY)
    assert len(files) == 1
    assert files[0].parent == tmp_path / "raw" / "imerg" / "2025" / "07" / "20"
    assert files[0].read_bytes() == NC.read_bytes()
    lines = (tmp_path / "raw" / store.MANIFEST).read_text().splitlines()
    assert len(lines) == 1
    entry = json.loads(lines[0])
    assert entry["source"] == "imerg" and entry["sha256"] == store.sha256(files[0])
    assert entry["url"].startswith("https://gpm1.gesdisc.eosdis.nasa.gov/opendap/")
    assert USER not in lines[0] and PASSWORD not in lines[0]  # no login in the log


def test_second_fetch_downloads_nothing_and_force_keeps_the_old_file(offline, monkeypatch):
    first = imerg.fetch(DAY)[0]
    calls = len(offline.calls)
    assert imerg.fetch(DAY) == []
    assert len(offline.calls) == calls

    class Later(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)

    monkeypatch.setattr(imerg, "datetime", Later)
    second = imerg.fetch(DAY, force=True)[0]
    assert second != first and first.read_bytes() == NC.read_bytes()
    assert store.latest_raw("imerg", DAY, imerg.PATTERN) == second


@pytest.mark.parametrize(
    "net",
    [
        FakeNet(cmr={"feed": {"entry": []}}),  # not listed in CMR yet
        FakeNet(status=404),  # listed, but not on the data server yet
    ],
)
def test_unpublished_day_is_no_data_not_an_error(offline, monkeypatch, tmp_path, net):
    monkeypatch.setattr(store, "http_get", net)
    assert imerg.fetch(DAY) == []
    assert imerg.harmonize(DAY) is None
    assert run.process("imerg", DAY, fetch=True, force=False) == "no data"
    assert not (tmp_path / "raw" / store.MANIFEST).exists()


def test_today_is_not_requested(offline):
    assert imerg.fetch(datetime.now(UTC).date()) == []
    assert offline.calls == []


def test_missing_login_is_a_clear_error_before_any_request(offline, monkeypatch):
    monkeypatch.setenv("EARTHDATA_PASSWORD", "")
    with pytest.raises(RuntimeError, match="EARTHDATA_USERNAME and EARTHDATA_PASSWORD"):
        imerg.fetch(DAY)
    assert offline.calls == []
    assert run.process("imerg", DAY, fetch=True, force=False).startswith("error: RuntimeError")


@pytest.mark.parametrize(
    "net",
    [
        FakeNet(status=401),
        FakeNet(data=b"<!DOCTYPE html><html>Earthdata Login</html>"),  # unapproved app
    ],
)
def test_refused_login_saves_nothing(offline, monkeypatch, tmp_path, net):
    monkeypatch.setattr(store, "http_get", net)
    with pytest.raises(RuntimeError, match="NASA GESDISC DATA ARCHIVE"):
        imerg.fetch(DAY)
    assert not (tmp_path / "raw").exists()


def test_http_get_uses_the_logged_in_session(monkeypatch):
    monkeypatch.setattr(requests, "get", lambda *a, **k: pytest.fail("used requests.get"))

    class Session:
        def get(self, url, **kwargs):
            assert kwargs["headers"]["User-Agent"] == store.USER_AGENT
            return FakeResponse(url=url)

    assert store.http_get("https://example.test/a", session=Session()).url.endswith("/a")


def test_login_goes_only_to_earthdata_over_https():
    session = imerg.EarthdataSession(USER, PASSWORD)

    def after_redirect(url):
        prepared = requests.Request("GET", url, headers={"Authorization": "Basic old"}).prepare()
        session.rebuild_auth(prepared, None)
        return prepared.headers.get("Authorization")

    assert after_redirect("https://urs.earthdata.nasa.gov/oauth/authorize?x=1").startswith("Basic ")
    assert after_redirect("http://urs.earthdata.nasa.gov/oauth/authorize") is None
    assert after_redirect("https://gpm1.gesdisc.eosdis.nasa.gov/opendap/x.nc4") is None
    assert after_redirect("https://urs.earthdata.nasa.gov.example.org/") is None


def test_request_asks_for_the_window_the_fixture_holds(offline):
    url = imerg.subset_url("https://example.test/opendap/f.nc4")
    i0, i1, j0, j1 = imerg._window()
    assert url == (
        f"https://example.test/opendap/f.nc4.nc4?precipitation[0:0][{i0}:{i1}][{j0}:{j1}],"
        f"time,lon[{i0}:{i1}],lat[{j0}:{j1}]"
    )
    with xr.open_dataset(NC, decode_times=False) as ds:
        np.testing.assert_allclose(ds["lon"], -179.95 + 0.1 * np.arange(i0, i1 + 1), atol=1e-4)
        np.testing.assert_allclose(ds["lat"], -89.95 + 0.1 * np.arange(j0, j1 + 1), atol=1e-4)
        assert ds["precipitation"].dims == ("time", "lon", "lat")


def test_cmr_picks_the_newest_version_and_its_opendap_link(offline, monkeypatch):
    older = GRANULE.replace("V07B", "V07A")
    other_day = GRANULE.replace("20250720", "20250719")
    entries = [
        {"title": f"GPM_3IMERGDE.07:{older}", "links": [{"href": f"https://x.test/data/{older}"}]},
        {"title": f"GPM_3IMERGDE.07:{other_day}", "links": []},
        {
            "title": f"GPM_3IMERGDE.07:{GRANULE}",
            "links": [{"href": f"https://x.test/opendap/{GRANULE}"}],
        },
    ]
    monkeypatch.setattr(store, "http_get", FakeNet(cmr={"feed": {"entry": entries}}))
    assert imerg._find(DAY) == (GRANULE, f"https://x.test/opendap/{GRANULE}")
    entries.pop()  # no OPeNDAP link listed: fall back to the GES DISC path
    assert imerg._find(DAY) == (older, f"{imerg.OPENDAP}/2025/07/{older}")


def test_harmonize_gives_daily_mm_on_the_pilot_grid_in_utc(offline, tmp_path):
    imerg.fetch(DAY)
    ds = imerg.harmonize(DAY)
    lons, lats = grid.target_coords()
    np.testing.assert_allclose(ds["lon"], lons)
    np.testing.assert_allclose(ds["lat"], lats)
    assert list(ds["time"].values) == [np.datetime64("2025-07-20T00:00", "ns")]
    assert ds["precipitation"].dims == ("time", "lat", "lon")
    assert ds["precipitation"].attrs["units"] == "mm"
    assert ds.attrs["source"] == "imerg" and ds.attrs["time_zone"] == "UTC"

    # Pilot lats match IMERG cell centres and pilot lons sit half a cell off,
    # so each value is the mean of the two IMERG cells either side in longitude.
    with xr.open_dataset(NC, decode_times=False) as raw:
        field = raw["precipitation"].isel(time=0)
        for y in (0, 3, 5):
            for x in (0, 2, 4):
                pair = field.sel(
                    lat=lats[y], lon=[lons[x] - 0.05, lons[x] + 0.05], method="nearest"
                )
                want = float(pair.mean())
                assert float(ds["precipitation"][0, y, x]) == pytest.approx(want, 1e-4)

    clean, issues = qc.validate("imerg", ds, DAY)
    assert issues == [] and clean.attrs["qc_masked_values"] == 0
    assert run.process("imerg", DAY, fetch=False, force=False) == "ok"
    assert store.clean_path("imerg", DAY).exists()


def test_impossible_value_is_masked(offline, tmp_path):
    def flood(nc):
        nc["precipitation"][0, 4, 4] = 9000.0  # lon 72.85, lat 19.05: no day has this

    place_raw(tmp_path, flood)
    clean, issues = qc.validate("imerg", imerg.harmonize(DAY), DAY)
    assert clean.attrs["qc_masked_values"] == 2  # the two pilot cells that use that IMERG cell
    assert [i.check for i in issues] == ["range"]
    assert float(clean["precipitation"].max()) < 1200


def test_hourly_rate_units_are_turned_into_a_daily_total(offline, tmp_path):
    with xr.open_dataset(NC, decode_times=False) as raw:
        daily = float(raw["precipitation"].sel(lat=19.05, lon=[72.75, 72.85]).mean())

    def per_hour(nc):
        nc["precipitation"][:] = nc["precipitation"][:] / 24
        nc["precipitation"].units = "mm/hr"

    place_raw(tmp_path, per_hour)
    ds = imerg.harmonize(DAY)
    value = float(ds["precipitation"].isel(time=0).sel(lat=19.05, lon=72.8))
    assert value == pytest.approx(daily, 1e-4)


@pytest.mark.parametrize(
    "edit, message",
    [
        (lambda nc: setattr(nc["precipitation"], "units", "kg m-2"), "unexpected .* units"),
        (lambda nc: nc["time"].__setitem__(0, nc["time"][0] + 86400), "holds 2025-07-21"),
    ],
)
def test_unexpected_file_is_refused(offline, tmp_path, edit, message):
    place_raw(tmp_path, edit)
    with pytest.raises(ValueError, match=message):
        imerg.harmonize(DAY)

"""IMERG Early Run daily source, tested offline against files laid out like the real V07 ones.

No network and no Earthdata login: CMR search and the download session are replaced by fakes.
"""

import json
import sys
import types
from datetime import date

import numpy as np
import pytest
import requests
import xarray as xr

from api.config import Settings
from pipelines import grid, qc, run, store
from pipelines.sources import SOURCES, imerg_early

DAY = date(2025, 7, 20)
NAME = "3B-DAY-E.MS.MRG.3IMERG.20250720-S000000-E235959.V07B.nc4"
URL = f"https://gpm1.gesdisc.eosdis.nasa.gov/data/GPM_L3/GPM_3IMERGDE.07/2025/07/{NAME}"


@pytest.fixture
def tmp_data(tmp_path, monkeypatch):
    fake = Settings("unused", "unused", (72.70, 18.85, 73.10, 19.35), tmp_path)
    for module in (store, grid, qc, imerg_early):
        monkeypatch.setattr(module, "settings", fake)
    monkeypatch.setattr(imerg_early.time, "sleep", lambda s: None)
    monkeypatch.setattr(imerg_early, "_session_cache", None)
    return tmp_path


def rain_field(lats, lons):
    """A smooth field, so regridding can be checked exactly: mm/day = lat * 10 + lon - 200."""
    return (lats[:, None] * 10 + lons[None, :] - 200).astype("float32")


def imerg_file(path, units="mm/day", lon_range=(68.0, 78.0), lat_range=(14.0, 24.0)):
    """A daily IMERG V07 file as GES DISC serves it, for a region instead of the globe:
    cell centres at x.x5, dimensions (time, lon, lat), -9999.9 for missing, counts per cell."""
    lons = np.round(np.arange(lon_range[0] + 0.05, lon_range[1], 0.1), 2)
    lats = np.round(np.arange(lat_range[0] + 0.05, lat_range[1], 0.1), 2)
    rain = rain_field(lats, lons)
    # a missing cell, stored as -9999.9: inside the kept margin, outside the pilot cells
    rain[np.isclose(lats, 18.05), np.isclose(lons, 71.95)] = np.nan
    count = np.full(rain.shape, 48, dtype="int16")
    ds = xr.Dataset(
        {
            "precipitation": (("time", "lon", "lat"), rain.T[None], {"units": units}),
            "precipitation_cnt": (("time", "lon", "lat"), count.T[None], {"units": "count"}),
            "time_bnds": (("time", "nv"), np.array([[0, 86400]], dtype="int32")),
        },
        coords={
            "time": (
                "time",
                np.array([1752969600], dtype="int32"),
                {"units": "seconds since 1970-01-01 00:00:00 UTC", "calendar": "julian"},
            ),
            "lon": ("lon", lons.astype("float32"), {"units": "degrees_east"}),
            "lat": ("lat", lats.astype("float32"), {"units": "degrees_north"}),
        },
        attrs={"FileHeader": "AlgorithmID=3IMERGD;AlgorithmVersion=3IMERGD_7.0"},
    )
    encoding = {
        "precipitation": {"_FillValue": np.float32(-9999.9), "zlib": True},
        "precipitation_cnt": {"_FillValue": np.int16(-9999)},
    }
    ds.to_netcdf(path, encoding=encoding)
    return path


class FakeResponse:
    def __init__(self, status=200, body=b""):
        self.status_code = status
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code}", response=self)

    def iter_content(self, chunk_size):
        for i in range(0, len(self.body), chunk_size):
            yield self.body[i : i + chunk_size]


class FakeSession:
    """Plays the given responses in order; an exception in the list is raised instead."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.urls = []

    def get(self, url, stream, timeout):
        self.urls.append(url)
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def offline(monkeypatch, session, links=(URL,)):
    searched = []
    monkeypatch.setattr(imerg_early, "_session", lambda: session)
    monkeypatch.setattr(imerg_early, "_search", lambda day: searched.append(day) or list(links))
    return searched


def raw_files(tmp_data):
    return sorted(p.name for p in (tmp_data / "raw" / "imerg_early").rglob("*") if p.is_file())


@pytest.fixture
def global_file(tmp_path):
    return imerg_file(tmp_path / "global.nc4").read_bytes()


def test_source_is_registered_with_a_daily_rain_schema():
    assert SOURCES["imerg_early"] is imerg_early
    spec = qc.SPECS["imerg_early"]
    assert spec.steps == 1 and spec.on_grid and spec.variables["precipitation"].units == "mm"
    assert "imerg_early" not in run.FORECAST_SOURCES


def test_pick_url_matches_the_day_and_takes_the_newest_version_letter():
    base = URL.rsplit("/", 1)[0]
    links = [
        f"{base}/3B-DAY-E.MS.MRG.3IMERG.20250719-S000000-E235959.V07B.nc4",  # day before
        f"{base}/{NAME}",
        f"{base}/{NAME.replace('V07B', 'V07C')}",
        f"s3://gesdisc-cumulus-prod-protected/GPM_L3/{NAME.replace('V07B', 'V07D')}",  # not https
        f"{base}/{NAME}.xml",
    ]
    assert imerg_early.pick_url(links, DAY) == f"{base}/{NAME.replace('V07B', 'V07C')}"
    assert imerg_early.pick_url([], DAY) is None


def test_pick_url_refuses_links_with_an_unexpected_name():
    with pytest.raises(ValueError, match="No GPM_3IMERGDE file"):
        imerg_early.pick_url([URL.replace("3B-DAY-E", "3B-DAY-L")], DAY)  # Late run, not Early


def test_fetch_keeps_a_logged_crop_with_the_original_values(tmp_data, monkeypatch, global_file):
    session = FakeSession(FakeResponse(body=global_file))
    offline(monkeypatch, session)
    [path] = imerg_early.fetch(DAY)

    assert path == store.raw_dir("imerg_early", DAY) / NAME.replace(".nc4", ".pilot.nc4")
    assert raw_files(tmp_data) == [path.name]  # the global download is gone
    assert session.urls == [URL]
    entry = json.loads((tmp_data / "raw" / store.MANIFEST).read_text().splitlines()[0])
    assert entry["source"] == "imerg_early" and entry["url"] == URL
    assert entry["sha256"] == store.sha256(path)

    with xr.open_dataset(path, mask_and_scale=False, decode_times=False) as crop:
        lons, lats = crop["lon"].values, crop["lat"].values
        assert lons.min() >= 72.70 - 1.0 - 1e-4 and lons.max() <= 73.10 + 1.0 + 1e-4
        assert lats.min() >= 18.85 - 1.0 - 1e-4 and lats.max() <= 19.35 + 1.0 + 1e-4
        assert crop["precipitation"].dims == ("time", "lon", "lat")
        assert crop["precipitation"].dtype == np.float32
        assert crop["precipitation"].attrs["_FillValue"] == np.float32(-9999.9)
        assert crop["precipitation_cnt"].dtype == np.int16
        assert crop["time_bnds"].values.tolist() == [[0, 86400]]
        assert crop.attrs["FileHeader"].startswith("AlgorithmID=3IMERGD")
        values = crop["precipitation"].values
    with xr.open_dataset(tmp_data / "global.nc4", mask_and_scale=False) as full:
        original = full["precipitation"].sel(lon=lons, lat=lats).values
    np.testing.assert_array_equal(values, original)  # bit for bit
    assert int((values == np.float32(-9999.9)).sum()) == 1  # the missing cell kept as stored


def test_second_fetch_does_not_search_or_download_again(tmp_data, monkeypatch, global_file):
    session = FakeSession(FakeResponse(body=global_file))
    searched = offline(monkeypatch, session)
    imerg_early.fetch(DAY)
    assert imerg_early.fetch(DAY, force=True) == []
    assert searched == [DAY]


def test_unpublished_day_is_no_data(tmp_data, monkeypatch):
    offline(monkeypatch, FakeSession(), links=[])
    assert imerg_early.fetch(DAY) == []
    assert run.process("imerg_early", DAY, fetch=True, force=False) == "no data"


def test_dropped_download_is_retried_from_scratch(tmp_data, monkeypatch, global_file):
    session = FakeSession(
        requests.ConnectionError("Connection reset"),
        FakeResponse(status=503),
        FakeResponse(body=global_file),
    )
    offline(monkeypatch, session)
    [path] = imerg_early.fetch(DAY)
    assert len(session.urls) == 3
    assert raw_files(tmp_data) == [path.name]


def test_download_that_keeps_failing_leaves_nothing_behind(tmp_data, monkeypatch):
    session = FakeSession(*[FakeResponse(status=502)] * imerg_early.TRIES)
    offline(monkeypatch, session)
    result = run.process("imerg_early", DAY, fetch=True, force=False)
    assert result.startswith("error: HTTPError: 502")
    assert raw_files(tmp_data) == []
    assert not (tmp_data / "raw" / store.MANIFEST).exists()


@pytest.mark.parametrize("status", [401, 403])
def test_refused_login_is_an_error_without_retries(tmp_data, monkeypatch, status):
    session = FakeSession(FakeResponse(status=status))
    offline(monkeypatch, session)
    with pytest.raises(PermissionError, match="NASA GESDISC DATA ARCHIVE"):
        imerg_early.fetch(DAY)
    assert len(session.urls) == 1
    assert raw_files(tmp_data) == []


def test_login_page_instead_of_data_is_an_error(tmp_data, monkeypatch):
    page = b"<!DOCTYPE html><html><title>Earthdata Login</title></html>"
    offline(monkeypatch, FakeSession(FakeResponse(body=page)))
    with pytest.raises(ValueError, match="did not return a netCDF-4 file"):
        imerg_early.fetch(DAY)
    assert raw_files(tmp_data) == []


def test_without_a_login_fetch_is_skipped_not_failed(tmp_data, monkeypatch, capsys):
    for var in ("EARTHDATA_USERNAME", "EARTHDATA_PASSWORD", "EARTHDATA_TOKEN"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setitem(sys.modules, "earthaccess", None)  # would fail if it were imported
    with pytest.raises(store.MissingCredentials, match="EARTHDATA_USERNAME"):
        imerg_early.fetch(DAY)

    result = run.process("imerg_early", DAY, fetch=True, force=False)
    assert result.startswith("skipped: ") and "EARTHDATA_PASSWORD" in result
    assert run.main(["--start", DAY.isoformat(), "--sources", "imerg_early"]) == 0
    assert "skipped=1  errors=0" in capsys.readouterr().out


def test_login_uses_only_the_environment_and_is_made_once(tmp_data, monkeypatch):
    monkeypatch.setenv("EARTHDATA_USERNAME", "someone")
    monkeypatch.setenv("EARTHDATA_PASSWORD", "secret")
    calls = []
    fake = types.SimpleNamespace(
        login=lambda strategy: calls.append(strategy) or types.SimpleNamespace(authenticated=True),
        get_requests_https_session=lambda: "session",
    )
    monkeypatch.setitem(sys.modules, "earthaccess", fake)
    assert imerg_early._session() == "session"
    assert imerg_early._session() == "session"
    assert calls == ["environment"]  # never "all", which may prompt for a password


def test_rejected_login_is_an_error(tmp_data, monkeypatch):
    monkeypatch.setenv("EARTHDATA_TOKEN", "expired")
    fake = types.SimpleNamespace(
        login=lambda strategy: types.SimpleNamespace(authenticated=False),
        get_requests_https_session=lambda: pytest.fail("no session without a login"),
    )
    monkeypatch.setitem(sys.modules, "earthaccess", fake)
    with pytest.raises(RuntimeError, match="Earthdata login failed"):
        imerg_early._session()


def test_search_asks_cmr_for_the_v07_early_daily_product(monkeypatch):
    seen = {}

    class Granule:
        def data_links(self, access):
            seen["access"] = access
            return [URL]

    def search_data(**kwargs):
        seen.update(kwargs)
        return [Granule()]

    monkeypatch.setitem(sys.modules, "earthaccess", types.SimpleNamespace(search_data=search_data))
    assert imerg_early._search(DAY) == [URL]
    assert seen == {
        "short_name": "GPM_3IMERGDE",
        "version": "07",
        "temporal": ("2025-07-20T00:00:00Z", "2025-07-20T23:59:59Z"),
        "access": "external",
    }


def put_raw(tmp_data, **kwargs):
    folder = store.raw_dir("imerg_early", DAY)
    folder.mkdir(parents=True, exist_ok=True)
    full = imerg_file(tmp_data / "global.nc4", **kwargs)
    imerg_early.crop(full, folder / NAME.replace(".nc4", ".pilot.nc4"))


def test_harmonize_puts_daily_rain_on_the_pilot_grid(tmp_data):
    put_raw(tmp_data)
    ds = imerg_early.harmonize(DAY)
    assert dict(ds.sizes) == {"time": 1, "lat": 6, "lon": 5}
    assert ds["time"].values[0] == np.datetime64("2025-07-20")
    rain = ds["precipitation"]
    assert rain.dims == ("time", "lat", "lon") and rain.attrs["units"] == "mm"
    # IMERG centres sit half a cell east and west of the pilot centres, so each pilot cell is
    # the mean of two IMERG cells; for a linear field that is the field at the pilot centre.
    lons, lats = grid.target_coords()
    np.testing.assert_allclose(rain.values[0], rain_field(lats, lons), atol=1e-3)
    assert ds.attrs["source"] == "imerg_early" and ds.attrs["raw_file"].endswith(".pilot.nc4")

    cleaned, issues = qc.validate("imerg_early", ds, DAY)
    assert issues == []


def test_harmonize_drops_cells_built_from_few_half_hours(tmp_data):
    put_raw(tmp_data)
    path = imerg_early._raw_path(DAY)
    with xr.open_dataset(path, mask_and_scale=False, decode_times=False) as src:
        ds = src.load()
    count = ds["precipitation_cnt"].values
    count[0, ds["lon"].values < 72.8, :] = 10  # the western IMERG columns saw only 10 of 48
    ds["precipitation_cnt"].values = count
    for var in ds.variables.values():
        var.encoding = {}
    path.unlink()
    ds.to_netcdf(path)

    out = imerg_early.harmonize(DAY)
    rain = out["precipitation"].values[0]
    assert np.isnan(rain[:, 0]).all()  # pilot lon 72.7 is made of IMERG 72.65 and 72.75
    assert np.isfinite(rain[:, 1:]).all()
    assert out.attrs["cells_with_few_samples"] > 0


def test_harmonize_refuses_unexpected_units(tmp_data):
    put_raw(tmp_data, units="mm/hr")
    with pytest.raises(ValueError, match="mm/hr"):
        imerg_early.harmonize(DAY)
    assert run.process("imerg_early", DAY, fetch=False, force=False).startswith("error: ")


def test_harmonize_without_raw_file_is_no_data(tmp_data):
    assert imerg_early.harmonize(DAY) is None


def test_crop_refuses_a_file_that_misses_the_pilot_box(tmp_data):
    full = imerg_file(tmp_data / "far.nc4", lon_range=(10.0, 12.0), lat_range=(40.0, 42.0))
    with pytest.raises(ValueError, match="does not cover the pilot box"):
        imerg_early.crop(full, tmp_data / "out.nc4")


def test_run_writes_a_clean_file_from_raw_without_a_login(tmp_data, monkeypatch):
    for var in ("EARTHDATA_USERNAME", "EARTHDATA_PASSWORD", "EARTHDATA_TOKEN"):
        monkeypatch.delenv(var, raising=False)
    put_raw(tmp_data)
    assert run.process("imerg_early", DAY, fetch=True, force=False) == "ok"
    with xr.open_dataset(store.clean_path("imerg_early", DAY)) as clean:
        assert clean["precipitation"].attrs["units"] == "mm"
        assert int(clean["precipitation"].isnull().sum()) == 0
    assert qc.check_clean_file("imerg_early", DAY) == []

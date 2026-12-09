"""Weather and river adapters on query cells (Stage 27a): ERA5, IMD, Single Runs, GloFAS.

Offline tests never touch the network: fixtures cut from real Open-Meteo answers in
tests/fixtures/, IMD and GloFAS grids built in the real layout. The database tests write rows
with source/model "pytest" and remove them; the data checks read what the backfill loaded and
skip when it was not run.
"""

import copy
import dataclasses
import json
from datetime import UTC, date, datetime
from pathlib import Path

import h3
import numpy as np
import pandas as pd
import pytest
import requests
import xarray as xr
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

import regions
from pipelines import catalog, ingest, series, store
from pipelines.sources import era5, glofas, imd_cells, single_runs
from regions import build

FIX = Path(__file__).parent / "fixtures"
ERA5 = json.loads((FIX / "era5" / "era5_2pts_3h.json").read_text(encoding="utf-8"))
RUNS = json.loads((FIX / "single_runs" / "ecmwf_ifs_2pts_4h.json").read_text(encoding="utf-8"))
CELLS = {"q1": (19.0, 72.85), "q2": (30.4, 79.5)}


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("network used in a test")

    monkeypatch.setattr(requests, "get", refuse)
    monkeypatch.setattr(requests.Session, "request", refuse)


@pytest.fixture
def tmp_data(monkeypatch, tmp_path):
    s = dataclasses.replace(store.settings, data_dir=tmp_path)
    for module in (store, catalog, era5):
        monkeypatch.setattr(module, "settings", s)
    return s


class _Resp:
    def __init__(self, body: bytes, url="https://example.org/x?latitude=1"):
        self.content, self.url, self.status_code = body, url, 200


# --- ERA5 ------------------------------------------------------------------------------------


def test_era5_parse_gives_utc_rows_per_cell_and_hour():
    rows, dropped = era5.parse(ERA5, ["q1", "q2"])
    assert dropped == 0 and len(rows) == 2 * 3
    first = rows[0]
    assert first["time"] == datetime(2024, 7, 1, 0, tzinfo=UTC)
    assert first["query_cell"] == "q1" and first["source"] == "era5"
    assert (first["precip_mm"], first["temp_c"], first["rh_pct"], first["wind_ms"]) == (
        0.3, 27.8, 92, 7.48,
    )  # fmt: skip
    assert rows[3]["query_cell"] == "q2" and rows[3]["temp_c"] == 14.9


def test_era5_impossible_values_dropped_and_counted():
    bad = copy.deepcopy(ERA5)
    bad[0]["hourly"]["precipitation"][1] = -2.0
    bad[1]["hourly"]["relative_humidity_2m"][0] = 140
    rows, dropped = era5.parse(bad, ["q1", "q2"])
    assert dropped == 2
    assert rows[1]["precip_mm"] is None and rows[3]["rh_pct"] is None
    assert rows[1]["temp_c"] == 27.9, "only the bad value goes, not the row"


def test_era5_answer_must_match_the_cells_and_be_utc():
    with pytest.raises(ValueError, match="locations"):
        era5.parse(ERA5, ["q1"])
    shifted = copy.deepcopy(ERA5)
    shifted[0]["utc_offset_seconds"] = 19800
    with pytest.raises(ValueError, match="UTC"):
        era5.parse(shifted, ["q1", "q2"])


def test_era5_call_weight_and_months():
    assert era5.weight(57, 31) == pytest.approx(57 * 31 / 14)
    assert era5.weight(6, 7) == 6
    assert era5.weight(1, 14, variables=20) == 2
    assert era5.months(date(2024, 6, 15), date(2024, 9, 1)) == [
        (date(2024, 6, 1), date(2024, 6, 30)),
        (date(2024, 7, 1), date(2024, 7, 31)),
        (date(2024, 8, 1), date(2024, 8, 31)),
        (date(2024, 9, 1), date(2024, 9, 30)),
    ]
    assert era5.months(date(2024, 12, 5), date(2025, 1, 2))[-1] == (
        date(2025, 1, 1), date(2025, 1, 31),
    )  # fmt: skip


def test_era5_fetch_saves_once_with_checksum(tmp_data, monkeypatch):
    calls = []
    body = json.dumps(ERA5).encode()
    monkeypatch.setattr(store, "http_get", lambda url, **k: calls.append(k) or _Resp(body))
    path = era5.fetch("demo", CELLS, date(2024, 7, 1), date(2024, 7, 31))
    assert path.read_bytes() == body and len(calls) == 1
    params = calls[0]["params"]
    assert params["models"] == "era5" and params["timezone"] == "GMT"
    assert params["latitude"] == "19.0000,30.4000"
    line = json.loads((tmp_data.raw_dir / store.MANIFEST).read_text(encoding="utf-8"))
    assert line["sha256"] == store.sha256(path) and "?" not in line["url"]
    assert era5.fetch("demo", CELLS, date(2024, 7, 1), date(2024, 7, 31)) == path
    assert len(calls) == 1, "a month on disk is not fetched again"


def test_era5_unfinished_month_is_no_data(tmp_data, monkeypatch):
    monkeypatch.setattr(store, "http_get", lambda *a, **k: pytest.fail("no request expected"))
    today = datetime.now(UTC).date()
    first = today.replace(day=1)
    assert era5.fetch("demo", CELLS, first, today) is None


def test_era5_waits_on_the_hourly_limit(monkeypatch):
    answers = [RuntimeError("Giving up: 429 from x"), RuntimeError("Giving up: 429 from x")]
    waits = []

    def get(url, **k):
        if answers:
            raise answers.pop(0)
        return _Resp(b"[]")

    monkeypatch.setattr(store, "http_get", get)
    monkeypatch.setattr(era5.time, "sleep", waits.append)
    assert era5._get({}).content == b"[]"
    assert waits == [era5.WAIT_429, era5.WAIT_429]


def test_era5_other_failures_are_not_retried(monkeypatch):
    monkeypatch.setattr(store, "http_get", lambda *a, **k: (_ for _ in ()).throw(
        RuntimeError("Giving up: 503")))  # fmt: skip
    monkeypatch.setattr(era5.time, "sleep", lambda s: pytest.fail("no wait expected"))
    with pytest.raises(RuntimeError, match="503"):
        era5._get({})


# --- Single Runs -----------------------------------------------------------------------------


def test_single_runs_parse_keeps_the_empty_run_hour():
    rows, dropped = single_runs.parse(RUNS, ["q1", "q2"], "ecmwf_ifs", date(2024, 7, 29))
    assert dropped == 0 and len(rows) == 8
    assert rows[0]["run_time"] == datetime(2024, 7, 29, tzinfo=UTC)
    assert rows[0]["valid_time"] == rows[0]["run_time"] and rows[0]["precip_mm"] is None
    assert rows[1]["precip_mm"] == 2.6 and rows[1]["model"] == "ecmwf_ifs"


def test_single_runs_missing_run_is_no_data(tmp_data, monkeypatch):
    def refuse(url, **k):
        resp = requests.Response()
        resp.status_code = 400
        raise requests.HTTPError("400", response=resp)

    monkeypatch.setattr(store, "http_get", refuse)
    assert single_runs.fetch("ecmwf_ifs", "demo", CELLS, date(2023, 10, 4)) is None
    assert not list(Path(tmp_data.raw_dir).rglob("*.json"))


def test_single_runs_fetch_asks_for_the_00z_run(tmp_data, monkeypatch):
    seen = []
    body = json.dumps(RUNS).encode()
    monkeypatch.setattr(store, "http_get", lambda url, **k: seen.append(k["params"]) or _Resp(body))
    path = single_runs.fetch("ecmwf_ifs", "demo", CELLS, date(2024, 7, 29))
    assert seen[0]["run"] == "2024-07-29T00:00" and seen[0]["models"] == "ecmwf_ifs"
    assert path.name == "ecmwf_ifs_demo_00Z_5d.json" and path.read_bytes() == body


def test_single_runs_first_dates_recorded():
    assert single_runs.FIRST_RUN["ecmwf_ifs"] == date(2024, 5, 1)
    assert set(single_runs.MODELS) <= set(single_runs.FIRST_RUN)


# --- IMD on cells ----------------------------------------------------------------------------


def _imd_year():
    times = pd.date_range("2005-07-25", "2005-07-27", freq="D")
    lats, lons = np.array([18.75, 19.0, 19.25]), np.array([72.5, 72.75, 73.0])
    data = np.full((3, 3, 3), 10.0)
    data[:, :, 0] = -999.0  # the sea column
    data[1, 1, 1] = 944.0  # 26 Jul 2005, Santacruz-like
    data[2, 1, 1] = 1500.0  # impossible
    return xr.DataArray(data, coords={"time": times, "lat": lats, "lon": lons},
                        dims=("time", "lat", "lon"))  # fmt: skip


def test_imd_cell_takes_the_nearest_point_with_data():
    rain = _imd_year()
    # a cell centre over the sea column snaps to the nearest land point
    rows, _ = imd_cells.sample(rain, {"sea": (19.0, 72.5), "land": (19.0, 72.75)},
                               date(2005, 7, 1), date(2005, 7, 31))  # fmt: skip
    by = {(r["query_cell"], r["day"]): r["rain_mm"] for r in rows}
    assert by[("land", date(2005, 7, 26))] == 944.0
    assert by[("sea", date(2005, 7, 26))] == 944.0


def test_imd_impossible_values_dropped_and_days_filtered():
    rows, dropped = imd_cells.sample(_imd_year(), {"c": (19.0, 72.75)}, date(2005, 7, 26),
                                     date(2005, 7, 27))  # fmt: skip
    assert dropped == 1
    assert [(r["day"], r["rain_mm"]) for r in rows] == [
        (date(2005, 7, 26), 944.0), (date(2005, 7, 27), None),
    ]  # fmt: skip
    assert all(isinstance(r["day"], date) for r in rows)


# --- GloFAS ----------------------------------------------------------------------------------


def _glofas_month(cell: str, variable: str = "avg_dis") -> xr.Dataset:
    lat, lon = h3.cell_to_latlng(cell)
    lats = np.round(np.arange(lat + 0.1, lat - 0.1, -0.05), 3)
    lons = np.round(np.arange(lon - 0.1, lon + 0.1, 0.05), 3)
    times = pd.date_range("2013-06-15", periods=3, freq="D")
    data = np.full((3, len(lats), len(lons)), 5.0, dtype="float32")
    j, i = len(lats) // 2, len(lons) // 2
    data[:, j, i] = [800.0, 4200.0, np.nan]  # the main river through the cell
    data[0, 0, 0] = -1.0
    return xr.Dataset(
        {variable: (("valid_time", "latitude", "longitude"), data, {"units": "m**3 s**-1"})},
        coords={"valid_time": times, "latitude": lats, "longitude": lons},
    )


def test_glofas_keeps_the_largest_river_in_each_cell():
    cell = h3.latlng_to_cell(30.4, 79.5, 5)
    far = h3.latlng_to_cell(19.0, 72.85, 5)
    rows, dropped = glofas.per_cell(_glofas_month(cell), [cell, far])
    by = {(r["query_cell"], r["day"]): r["discharge_m3s"] for r in rows}
    assert by[(cell, date(2013, 6, 15))] == 800.0
    assert by[(cell, date(2013, 6, 16))] == 4200.0
    assert by[(cell, date(2013, 6, 17))] == 5.0, "a missing pixel falls back to the others"
    assert by[(far, date(2013, 6, 15))] is None, "no grid point inside: missing, not zero"
    assert dropped == 1


def test_glofas_request_is_cropped_and_complete():
    pack = regions.load("uttarakhand_alaknanda")
    req = glofas.request(pack, 2024, 2)
    assert req["area"] == [31.15, 78.75, 29.85, 80.15]  # N, W, S, E
    assert len(req["day"]) == 29 and req["month"] == ["02"] and req["year"] == ["2024"]
    assert req["variable"] == ["average_river_discharge_in_the_last_24_hours"]
    assert req["timespan"] == ["time_mean"]
    assert not {"hyear", "hmonth", "hday"} & set(req), "EWDS rejects the old field names"


def test_glofas_reads_files_in_the_old_variable_name():
    cell = h3.latlng_to_cell(30.4, 79.5, 5)
    rows, _ = glofas.per_cell(_glofas_month(cell, "dis24"), [cell])
    assert rows[1]["discharge_m3s"] == 4200.0


def test_glofas_without_a_key_is_blocked_and_asks_nothing(monkeypatch):
    monkeypatch.delenv(glofas.KEY_ENV, raising=False)
    monkeypatch.setattr(glofas, "fetch", lambda *a, **k: pytest.fail("no download expected"))
    out = glofas.ingest(regions.load("uttarakhand_alaknanda"), None, date(2013, 6, 1),
                        date(2013, 6, 30))  # fmt: skip
    assert out == {"blocked": "EWDS_API_KEY is not set in .env", "requests": 0}


def test_glofas_marked_blocked_in_the_pack():
    pack = regions.load("uttarakhand_alaknanda")
    assert "glofas" in pack.sources and "EWDS_API_KEY" in pack.blocked_sources["glofas"]


# --- Packs and command line ------------------------------------------------------------------


def test_population_source_per_pack():
    assert regions.load("mumbai").population == "hrsl"
    assert regions.load("uttarakhand_alaknanda").population == "worldpop"


@pytest.mark.parametrize(
    "argv",
    [
        ["--region", "mumbai", "--source", "era5"],
        ["--region", "mumbai", "--source", "era5", "--start", "2024-07-01"],
        ["--region", "mumbai", "--source", "imd", "--start", "2024-07-02", "--end", "2024-07-01"],
        ["--region", "mumbai", "--source", "osm", "--cost"],
    ],
)
def test_ingest_refuses_bad_dated_arguments(argv):
    with pytest.raises(SystemExit):
        ingest.main(argv)


# --- Database --------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def db():
    from api.db import engine, init_db

    try:
        with engine.connect() as c:
            c.execute(text("SELECT 1"))
    except OperationalError:
        pytest.skip("database not running")
    init_db()
    yield engine
    with engine.begin() as c:
        c.execute(text("DELETE FROM weather_hourly WHERE source = 'pytest'"))
        c.execute(text("DELETE FROM rain_daily WHERE source = 'pytest'"))


def test_upsert_twice_replaces_rows(db):
    t = datetime(2001, 1, 1, 1, tzinfo=UTC)
    row = {"source": "pytest", "query_cell": "pytest_q", "time": t, "precip_mm": 1.0,
           "temp_c": 20.0, "rh_pct": 50.0, "wind_ms": 2.0}  # fmt: skip
    series.upsert(db, "weather_hourly", [row])
    series.upsert(db, "weather_hourly", [{**row, "precip_mm": 3.5}])
    with db.connect() as c:
        got = c.execute(
            text("SELECT count(*), max(precip_mm) FROM weather_hourly WHERE source = 'pytest'")
        ).one()
    assert tuple(got) == (1, 3.5)


def test_every_cell_reads_its_res5_parent(db):
    build.set_query_cells("mumbai")
    with db.connect() as c:
        rows = c.execute(
            text(
                "SELECT c.cell_id, c.query_cell FROM cells c JOIN region_cells rc USING (cell_id) "
                "WHERE rc.region_id = 'mumbai'"
            )
        ).fetchall()
    assert rows and all(q == h3.cell_to_parent(cell, 5) for cell, q in rows)
    cell, q = rows[0]
    series.upsert(db, "weather_hourly", [
        {"source": "pytest", "query_cell": q, "time": datetime(2001, 1, 1, 2, tzinfo=UTC),
         "precip_mm": 7.0, "temp_c": None, "rh_pct": None, "wind_ms": None},
    ])  # fmt: skip
    with db.connect() as c:
        got = c.execute(
            text(
                "SELECT precip_mm FROM cell_weather_hourly WHERE cell_id = :c AND source = 'pytest'"
            ),
            {"c": cell},
        ).scalar()
    assert got == 7.0


def test_migration_003_recorded_once(db):
    with db.connect() as c:
        n = c.execute(
            text("SELECT count(*) FROM schema_migrations WHERE name = '003_weather.sql'")
        ).scalar()
    assert n == 1


# --- Data checks on what the backfill loaded --------------------------------------------------


@pytest.mark.parametrize("name", regions.names())
def test_era5_months_loaded_have_no_gaps(db, name):
    cells = list(build.query_cells(name))
    with db.connect() as c:
        rows = c.execute(
            text(
                "SELECT query_cell, date_trunc('month', time AT TIME ZONE 'UTC') AS m, count(*), "
                "count(precip_mm) FROM weather_hourly WHERE source = 'era5' "
                "AND query_cell = ANY(:q) GROUP BY 1, 2"
            ),
            {"q": cells},
        ).fetchall()
    if not rows:
        pytest.skip(f"no ERA5 loaded for {name}")
    months = {m for _, m, _, _ in rows}
    assert len(rows) == len(months) * len(cells), "every query cell has every month"
    for cell, m, n, with_rain in rows:
        hours = pd.Period(m, "M").days_in_month * 24
        assert n == hours and with_rain == hours, f"{cell} {m:%Y-%m}: {n} of {hours} hours"


@pytest.mark.parametrize("name", regions.names())
def test_imd_years_loaded_have_every_day(db, name):
    cells = list(build.query_cells(name))
    with db.connect() as c:
        rows = c.execute(
            text(
                "SELECT extract(year FROM day)::int, count(*), count(rain_mm) FROM rain_daily "
                "WHERE source = 'imd' AND query_cell = ANY(:q) GROUP BY 1"
            ),
            {"q": cells},
        ).fetchall()
    if not rows:
        pytest.skip(f"no IMD loaded for {name}")
    for year, n, with_rain in rows:
        days = 366 if pd.Timestamp(year=year, month=12, day=31).dayofyear == 366 else 365
        assert n == days * len(cells), f"{year}: {n} rows"
        assert with_rain == n, f"{year}: some days without rain values"


def test_mumbai_population_from_hrsl(db):
    with db.connect() as c:
        source, people = c.execute(
            text(
                "SELECT max(population_source), sum(population) FROM cells c "
                "JOIN region_cells rc USING (cell_id) WHERE rc.region_id = 'mumbai' AND c.res = 8"
            )
        ).one()
    if not source or not source.startswith("HRSL"):
        pytest.skip("run python -m pipelines.ingest --region mumbai --source hrsl")
    assert 11e6 < people < 15e6, "near the 12.4 M of the 2011 Census"

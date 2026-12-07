"""Time machine per cell (Stage 29a): as-of rule, baseline, synthetic scenarios, replay database.

Offline tests use small frames. The database tests run real replays (deterministic, so the
same rows come back) into the replay database and check that the live database is untouched.
"""

import dataclasses
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import h3
import numpy as np
import pandas as pd
import pytest
import requests
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, OperationalError

import regions
from replay import baseline, db, rain, run, synthetic
from replay.__main__ import main as replay_main

ROOT = Path(__file__).resolve().parents[1]
UTC0 = datetime(2025, 8, 18, 18, 30, tzinfo=UTC)  # 19 Aug 2025 00:00 IST


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("network used in a test")

    monkeypatch.setattr(requests, "get", refuse)
    monkeypatch.setattr(requests.Session, "request", refuse)


def _hours(cell: str, start: datetime, values: list[float]) -> pd.DataFrame:
    return pd.DataFrame(
        {"query_cell": cell, "time": [start + timedelta(hours=i + 1) for i in range(len(values))],
         "precip_mm": values}
    )  # fmt: skip


# --- As-of rule ------------------------------------------------------------------------------


def test_an_hour_belongs_to_the_ist_day_it_ends_in():
    assert rain.ist_day(UTC0) == date(2025, 8, 18), "the hour ending at midnight IST"
    assert rain.ist_day(UTC0 + timedelta(minutes=1)) == date(2025, 8, 19)
    assert rain.ist_day_start(date(2025, 8, 19)) == UTC0


def test_forecast_runs_must_be_six_hours_old():
    assert rain.forecast_cutoff(UTC0) == UTC0 - timedelta(hours=6)


def test_observed_stops_and_forecast_starts_at_the_issue_time():
    issued = UTC0 + timedelta(hours=10)
    obs = _hours("q", UTC0, [1.0] * 24)  # the whole day observed (later hours exist in the DB)
    fc = _hours("q", UTC0, [2.0] * 24)  # the whole day forecast (earlier hours too)
    out = rain.daily(obs, fc, issued, [date(2025, 8, 19)]).iloc[0]
    assert out["observed_mm"] == 10.0, "only the 10 observed hours up to the issue time"
    assert out["forecast_mm"] == 28.0, "only the 14 forecast hours after it"
    assert out["missing_hours"] == 0 and out["rain_mm"] == 38.0


def test_missing_hours_are_counted_not_filled():
    obs = _hours("q", UTC0, [1.0] * 5)
    out = rain.daily(obs, obs.iloc[:0], UTC0 + timedelta(days=1), [date(2025, 8, 19)]).iloc[0]
    assert out["missing_hours"] == 19 and out["rain_mm"] == 5.0


def test_three_day_rain_needs_three_days():
    table = pd.DataFrame({"query_cell": "q", "day": [date(2025, 8, d) for d in (17, 18, 19)],
                          "rain_mm": [10.0, 20.0, 30.0]})  # fmt: skip
    out = rain.three_day(table, list(table["day"]))
    assert out["rain3_mm"].isna().tolist() == [True, True, False]
    assert out["rain3_mm"].iloc[-1] == 60.0


# --- Baseline --------------------------------------------------------------------------------


def test_imd_bands():
    assert baseline.band([64.4, 64.5, 115.6, 204.5, np.nan], baseline.FLOOD_MM).tolist() == [
        0, 1, 2, 3, 0,
    ]  # fmt: skip


def test_flood_level_follows_hand():
    rain_mm = [150.0] * 4  # very heavy: orange
    assert baseline.flood_level(rain_mm, [1.0, 10.0, 30.0, np.nan]).tolist() == [2, 1, 0, 2]


def test_landslide_level_follows_slope():
    rain3 = [320.0] * 4  # red on steep ground
    assert baseline.landslide_level(rain3, [30.0, 20.0, 10.0, np.nan]).tolist() == [3, 2, 0, 2]


def test_more_rain_never_lowers_a_level():
    cells = pd.DataFrame({"cell_id": ["a", "b"], "query_cell": "q", "hand_p10_m": [1.0, 8.0],
                          "slope_mean_deg": [30.0, 18.0]})  # fmt: skip
    day = pd.DataFrame({"query_cell": "q", "day": [date(2025, 8, 19)], "rain_mm": [90.0],
                        "rain3_mm": [200.0]})  # fmt: skip
    once = run.levels(cells, day, {"flood", "landslide"})
    twice = run.levels(cells, day.assign(rain_mm=180.0, rain3_mm=400.0), {"flood", "landslide"})
    key = ["cell_id", "hazard"]
    merged = once.merge(twice, on=key, how="right", suffixes=("_1", "_2")).fillna({"level_1": 0})
    assert (merged["level_2"] >= merged["level_1"]).all() and len(twice) >= len(once)


# --- Synthetic -------------------------------------------------------------------------------


def test_scale_and_shift():
    hours = _hours("q", UTC0, [1.0, 2.0])
    assert synthetic.scale(hours, 1.5)["precip_mm"].tolist() == [1.5, 3.0]
    assert (synthetic.shift_time(hours, 1)["time"] - hours["time"]).eq(timedelta(days=1)).all()
    with pytest.raises(ValueError):
        synthetic.scale(hours, 0)
    with pytest.raises(ValueError, match="future"):
        synthetic.shift_time(hours, -1)


def test_moving_north_takes_the_southern_neighbours_rain():
    centre = h3.latlng_to_cell(30.4, 79.4, 5)
    ring = list(h3.grid_ring(centre, 1))
    cells = [centre, *ring]
    mapping = synthetic.upwind(cells, "N")
    south = mapping[centre]
    assert south in ring and h3.cell_to_latlng(south)[0] < h3.cell_to_latlng(centre)[0]
    lonely = h3.latlng_to_cell(19.0, 72.8, 5)
    assert synthetic.upwind([lonely], "N") == {lonely: lonely}, "no neighbour: keeps its own"
    with pytest.raises(ValueError):
        synthetic.upwind(cells, "UP")


def test_run_ids_are_stable_and_differ_by_setting():
    a = run.run_id("mumbai", UTC0, "forecast", 1.0, 0, None)
    assert a == run.run_id("mumbai", UTC0, "forecast", 1.0, 0, None)
    assert a != run.run_id("mumbai", UTC0, "forecast", 1.5, 0, None)
    assert a != run.run_id("mumbai", UTC0, "observed_as_forecast", 1.0, 0, None)


def test_lead_time_rule():
    assert run.lead_time({0: True, 1: True, 2: False}) == 1
    assert run.lead_time({0: False, 1: True, 2: True}) is None
    assert run.lead_time({0: True, 1: False, 2: True}) == 0


def test_bad_requests_refused_before_any_database_use(monkeypatch):
    monkeypatch.setattr(db, "read_live", lambda: pytest.fail("no database expected"))
    pack = regions.load("mumbai")
    with pytest.raises(ValueError, match="time zone"):
        run.replay(pack, datetime(2025, 8, 19))
    with pytest.raises(ValueError, match="mode"):
        run.replay(pack, UTC0, mode="guess")
    for argv in (["--region", "mumbai", "--at", "2025-08-19T00:00"],
                 ["--region", "mumbai", "--at", "2025-08-19T00:00+05:30", "--shift-days", "-1"],
                 ["--region", "mumbai"]):  # fmt: skip
        with pytest.raises(SystemExit):
            replay_main(argv)


def test_replay_database_must_differ_from_the_live_one(monkeypatch):
    same = dataclasses.replace(db.settings, replay_database_url=db.settings.database_url)
    monkeypatch.setattr(db, "settings", same)
    with pytest.raises(RuntimeError, match="other than the live one"):
        db.replay_url()


def test_nothing_outside_replay_reads_replay_results():
    pattern = re.compile(r"cell_risk|hazardlens_replay|event_replays|^\s*(from|import) replay\b",
                         re.M)  # fmt: skip
    # api/config.py names the replay database for replay/db.py and reads nothing;
    # api/regions_view.py shows non-synthetic event replays on the map, marked TEST, through GET
    # routes only (the user allowed it on 2026-12-07; the test below keeps it out of everything).
    allowed = {"api/config.py", "api/regions_view.py"}
    found = []
    for folder in ("api", "models", "feedback", "pipelines", "alerts", "delivery", "console"):
        for path in (ROOT / folder).rglob("*.py"):
            name = path.relative_to(ROOT).as_posix()
            if name not in allowed and pattern.search(path.read_text(encoding="utf-8")):
                found.append(name)
    assert found == [], "replay output (TEST, maybe synthetic) must never feed models or alerts"


def test_the_map_view_of_replays_feeds_nothing():
    """api/regions_view.py may read replay results only to show them: no other module imports it
    (api/main.py mounts its router), its routes are GET only, and it never shows synthetic runs."""
    pattern = re.compile(r"regions_view")
    found = []
    for folder in ("api", "models", "feedback", "pipelines", "alerts", "delivery", "console",
                   "reports", "relay", "assistant", "scripts", "regions"):  # fmt: skip
        for path in (ROOT / folder).rglob("*.py"):
            name = path.relative_to(ROOT).as_posix()
            if name in {"api/regions_view.py", "api/main.py"}:
                continue
            if pattern.search(path.read_text(encoding="utf-8")):
                found.append(name)
    assert found == []
    main_py = (ROOT / "api" / "main.py").read_text(encoding="utf-8")
    assert re.findall(r"regions_view\.\w+", main_py) == ["regions_view.router"]
    from api import regions_view

    assert all(r.methods == {"GET"} for r in regions_view.router.routes)
    source = (ROOT / "api" / "regions_view.py").read_text(encoding="utf-8")
    replay_reads = source.count("FROM event_replays")
    assert replay_reads == source.count("NOT r.synthetic") == 3
    assert "INSERT" not in source.upper().replace("INSERTED", "")
    assert not re.search(r"(UPDATE|DELETE)", source)


# --- Database --------------------------------------------------------------------------------

LIVE_TABLES = ("events", "event_cells", "weather_hourly", "forecast_runs", "rain_daily",
               "cells", "citizen_reports", "risk_runs")  # fmt: skip


@pytest.fixture(scope="module")
def dbs():
    try:
        with db.live_engine().connect() as c:
            c.execute(text("SELECT 1"))
    except OperationalError:
        pytest.skip("database not running")
    db.init()
    return db.live_engine(), db.engine()


def _counts(live):
    with live.connect() as c:
        names = {r[0] for r in c.execute(text("SELECT tablename FROM pg_tables"))}
        return {t: c.execute(text(f"SELECT count(*) FROM {t}")).scalar()
                for t in LIVE_TABLES if t in names}  # fmt: skip


@pytest.fixture(scope="module")
def real(dbs):
    live, _ = dbs
    before = _counts(live)
    info = run.replay(regions.load("mumbai"), UTC0)
    return before, info


def test_the_live_database_cannot_be_written_from_a_replay(dbs):
    with pytest.raises(DBAPIError, match="read-only"), db.read_live() as conn:
        conn.execute(text("UPDATE cells SET population = population WHERE false"))


def test_a_replay_changes_nothing_live(dbs, real):
    live, _ = dbs
    before, _ = real
    assert _counts(live) == before
    with live.connect() as c:
        assert c.execute(text("SELECT to_regclass('cell_risk')")).scalar() is None


def test_the_forecast_run_is_older_than_the_issue_time(dbs, real):
    _, info = real
    run_time = datetime.fromisoformat(info["forecast_run"])
    assert run_time <= UTC0 - timedelta(hours=6)
    assert info["missing_hours"] == 0
    with dbs[1].connect() as c:
        later = c.execute(
            text("SELECT max(observed_mm) FROM query_rain WHERE run_id = :r AND day >= :d"),
            {"r": info["run_id"], "d": date(2025, 8, 19)},
        ).scalar()
    assert later == 0, "no rain observed after the issue time"


def test_replaying_twice_gives_the_same_rows(dbs, real):
    _, rep = dbs
    _, info = real

    def rows():
        with rep.connect() as c:
            return c.execute(
                text("SELECT cell_id, hazard, day, level FROM cell_risk WHERE run_id = :r "
                     "ORDER BY 1, 2, 3"), {"r": info["run_id"]}
            ).fetchall()  # fmt: skip

    first = rows()
    with rep.connect() as c:
        cited_before = c.execute(text("SELECT count(*) FROM event_replays WHERE run_id = :r"),
                                 {"r": info["run_id"]}).scalar()  # fmt: skip
    again = run.replay(regions.load("mumbai"), UTC0)
    assert again["run_id"] == info["run_id"] and rows() == first
    with rep.connect() as c:
        cited = c.execute(text("SELECT count(*) FROM event_replays WHERE run_id = :r"),
                          {"r": info["run_id"]}).scalar()  # fmt: skip
    with rep.connect() as c:
        replayed = c.execute(
            text("SELECT count(*) FROM event_replays WHERE region_id = 'mumbai' "
                 "AND event_day = '2025-08-19'")
        ).scalar()  # fmt: skip
    if replayed:  # the 19 Aug 2025 event at lead 0 cites exactly this run
        assert cited_before == 1
    assert cited == cited_before, "re-running a replay must keep the event summaries citing it"
    with rep.connect() as c:
        n = c.execute(text("SELECT count(*) FROM replay_runs WHERE run_id = :r"),
                      {"r": info["run_id"]}).scalar()  # fmt: skip
    assert n == 1


def test_synthetic_doubling_is_marked_and_never_lowers_a_level(dbs, real):
    _, rep = dbs
    _, info = real
    double = run.replay(regions.load("mumbai"), UTC0, scale=2.0)
    with rep.connect() as c:
        flags = c.execute(text("SELECT synthetic, is_test FROM replay_runs WHERE run_id = :r"),
                          {"r": double["run_id"]}).one()  # fmt: skip
        lower = c.execute(
            text(
                "SELECT count(*) FROM cell_risk a LEFT JOIN cell_risk b ON b.run_id = :d "
                "AND b.cell_id = a.cell_id AND b.hazard = a.hazard AND b.day = a.day "
                "WHERE a.run_id = :r AND coalesce(b.level, 0) < a.level"
            ),
            {"r": info["run_id"], "d": double["run_id"]},
        ).scalar()
    assert tuple(flags) == (True, True) and lower == 0


def test_the_replay_database_refuses_a_live_run(dbs):
    with pytest.raises(DBAPIError), dbs[1].begin() as c:
        c.execute(
            text("INSERT INTO replay_runs (run_id, region_id, issued_at, mode, synthetic, "
                 "is_test) VALUES ('pytest-live', 'mumbai', now(), 'forecast', false, false)")
        )  # fmt: skip


# --- Data checks on the event replays ---------------------------------------------------------


def test_every_event_replayed_at_the_leads_of_its_mode(dbs):
    _, rep = dbs
    with rep.connect() as c:
        rows = c.execute(
            text("SELECT e.region_id, e.event_day, e.hazard, min(r.mode), max(r.mode), "
                 "count(DISTINCT e.lead_days) FROM event_replays e JOIN replay_runs r "
                 "USING (run_id) GROUP BY 1, 2, 3")
        ).fetchall()  # fmt: skip
        missing = c.execute(
            text("SELECT coalesce(sum(q.missing_hours), 0) FROM query_rain q JOIN event_replays "
                 "e USING (run_id) WHERE q.day >= e.event_day - 2")
        ).scalar()  # fmt: skip
    if not rows:
        pytest.skip("run python -m replay --events")
    forecast = [r for r in rows if r[3] == "forecast"]
    assert len(forecast) >= 7
    for region, day, hazard, low, high, n in rows:
        assert low == high, f"{region} {day}: one mode per event"
        assert n == (len(run.LEADS) if low == "forecast" else 1), f"{region} {day} {hazard}"
        assert (low == "forecast") == (day - timedelta(days=max(run.LEADS)) >= run.FORECAST_FROM)
    assert missing == 0

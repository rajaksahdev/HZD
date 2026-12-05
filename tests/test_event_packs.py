"""Event packs (Stage 29b): Wayanad, Sikkim, Kullu + Mandi; their events and replays.

Offline tests read the committed pack files and the hand-kept event list. Database tests check
the built packs, the event links and the stored replays (skipped until those were run).
"""

from datetime import date, datetime, timedelta

import pandas as pd
import pytest
import requests
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

import regions
from pipelines import events
from regions import build
from replay import db as replay_db
from replay import rain, run

NEW = {
    "wayanad": (2_500, 3_600),
    "sikkim": (8_500, 11_000),
    "himachal_kullu_mandi": (10_500, 14_000),
}
# Hand-kept events of the new packs: (pack, day, hazard)
EVENTS = [
    ("wayanad", date(2024, 7, 30), "landslide"),
    ("sikkim", date(2023, 10, 3), "glof"),
    ("sikkim", date(2023, 10, 4), "glof"),
    ("himachal_kullu_mandi", date(2023, 7, 9), "flood"),
    ("himachal_kullu_mandi", date(2025, 6, 30), "flash_flood"),
]


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("network used in a test")

    monkeypatch.setattr(requests, "get", refuse)
    monkeypatch.setattr(requests.Session, "request", refuse)


# --- Offline ---------------------------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(NEW))
def test_event_pack_files(name):
    pack = regions.load(name)
    assert pack.area_layer == "district" and pack.osm is not None
    assert {"era5", "single_runs", "imd"} <= set(pack.sources)
    units = pack.layer("district").units
    assert units and all(u.lgd is None and u.lgd_note for u in units), "no unsourced LGD codes"


def test_packs_do_not_overlap():
    boxes = [regions.load(n).bbox for n in regions.names()]
    for i, a in enumerate(boxes):
        for b in boxes[i + 1 :]:
            assert a[2] < b[0] or b[2] < a[0] or a[3] < b[1] or b[3] < a[1]


def test_each_hand_kept_event_falls_in_exactly_one_pack():
    table = pd.read_csv(events.HILL_CSV, dtype=str, keep_default_na=False)
    packs = [regions.load(n) for n in regions.names()]
    for r in table.itertuples():
        lat, lon = float(r.lat), float(r.lon)
        inside = [p.name for p in packs if events._in_bbox(p, lat, lon)]
        assert len(inside) == 1, f"{r.date} {r.place}: {inside}"
        assert r.source_url.startswith("https://")
        assert r.time_ist == "" or len(r.time_ist) == 5
        assert r.reviewed == "no", "nobody has reviewed the list yet"


def test_new_event_rows_found():
    table = pd.read_csv(events.HILL_CSV, dtype=str, keep_default_na=False)
    got = {(d, h) for d, h in zip(table["date"], table["hazard"], strict=True)}
    for _, day, hazard in EVENTS:
        assert (day.isoformat(), hazard) in got


def test_event_mode_follows_the_forecast_archive():
    assert run.event_mode(date(2024, 7, 30)) == "forecast"
    assert run.event_mode(date(2023, 10, 4)) == "observed_as_forecast"
    assert run.event_mode(run.FORECAST_FROM + timedelta(days=2)) == "forecast"
    assert run.event_mode(run.FORECAST_FROM + timedelta(days=1)) == "observed_as_forecast"


def test_window_covers_every_lead():
    start, end = run.window(date(2024, 7, 30))
    assert start == rain.ist_day_start(date(2024, 7, 26))  # two days before the 2-day lead
    assert end == rain.ist_day_start(date(2024, 8, 2))  # end of the third day from the event


# --- Database --------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def live():
    from api.db import engine

    try:
        with engine.connect() as c:
            c.execute(text("SELECT 1"))
    except OperationalError:
        pytest.skip("database not running")
    return engine


def _one(engine, sql, **params):
    with engine.connect() as c:
        return c.execute(text(sql), params).one()


@pytest.mark.parametrize("name", sorted(NEW))
def test_pack_cells_built(live, name):
    n, no_district, no_query = _one(
        live,
        "SELECT count(*), count(*) FILTER (WHERE c.census_district IS NULL), "
        "count(*) FILTER (WHERE c.query_cell IS NULL) FROM cells c JOIN region_cells rc "
        "USING (cell_id) WHERE rc.region_id = :r AND c.res = 8",
        r=name,
    )
    if n == 0:
        pytest.skip(f"run python -m regions.build --region {name}")
    low, high = NEW[name]
    assert low <= n <= high
    assert no_district == 0 and no_query == 0


@pytest.mark.parametrize("name", sorted(NEW))
def test_pack_cells_sit_in_their_own_districts(live, name):
    codes = [u.census for u in regions.load(name).layer("district").units]
    (bad,) = _one(
        live,
        "SELECT count(*) FROM cells c JOIN region_cells rc USING (cell_id) "
        "WHERE rc.region_id = :r AND c.res = 8 AND NOT c.census_district = ANY(:k)",
        r=name, k=codes,
    )  # fmt: skip
    assert bad == 0


@pytest.mark.parametrize("pack, day, hazard", EVENTS)
def test_hand_kept_events_link_to_cells(live, pack, day, hazard):
    n_events, n_cells = _one(
        live,
        "SELECT count(DISTINCT e.event_id), count(ec.cell_id) FROM events e LEFT JOIN "
        "event_cells ec USING (event_id) WHERE e.region_id = :r AND e.source = 'hill_csv' "
        "AND e.day = :d AND e.hazard = :h",
        r=pack, d=day, h=hazard,
    )  # fmt: skip
    if n_events == 0:
        pytest.skip(f"run python -m pipelines.events --region {pack}")
    assert n_cells >= n_events, "every event links to at least one cell"


def test_era5_window_check(live):
    queries = sorted(build.query_cells("wayanad"))
    if not queries:
        pytest.skip("wayanad not built")
    with live.connect() as c:
        loaded = run.era5_complete(c, queries, *run.window(date(2024, 7, 30)))
        if not loaded:
            pytest.skip("ERA5 for July-August 2024 not loaded for wayanad")
        assert not run.era5_complete(c, queries, *run.window(date(2010, 7, 30)))


@pytest.fixture(scope="module")
def replays(live):
    replay_db.init()
    with replay_db.engine().connect() as c:
        rows = c.execute(
            text("SELECT e.region_id, e.event_day, e.hazard, e.lead_days, r.mode, r.synthetic "
                 "FROM event_replays e JOIN replay_runs r USING (run_id)")
        ).fetchall()  # fmt: skip
    table = pd.DataFrame(rows, columns=["region", "day", "hazard", "lead", "mode", "synthetic"])
    if not set(NEW) & set(table["region"]):
        pytest.skip("run python -m replay --events")
    return table


@pytest.mark.parametrize("pack, day, hazard", EVENTS)
def test_every_hand_kept_event_replayed(replays, pack, day, hazard):
    mine = replays[(replays["region"] == pack) & (replays["day"] == day)
                   & (replays["hazard"] == run.HAZARDS[hazard])]  # fmt: skip
    assert len(mine), f"{pack} {day} {hazard} not replayed"
    expected = run.event_mode(day)
    assert set(mine["mode"]) == {expected}
    assert sorted(mine["lead"]) == (list(run.LEADS) if expected == "forecast" else [0])
    assert not mine["synthetic"].any()


def test_observed_replays_read_no_forecast_run(replays):
    with replay_db.engine().connect() as c:
        bad = c.execute(
            text("SELECT count(*) FROM replay_runs WHERE mode = 'observed_as_forecast' "
                 "AND (forecast_run IS NOT NULL OR model IS NOT NULL)")
        ).scalar()  # fmt: skip
    assert bad == 0


def test_forecast_replays_use_a_run_issued_six_hours_before(replays):
    with replay_db.engine().connect() as c:
        rows = c.execute(
            text("SELECT issued_at, forecast_run FROM replay_runs WHERE mode = 'forecast'")
        ).fetchall()
    assert rows
    for issued, run_time in rows:
        assert run_time <= issued - timedelta(hours=6)
        assert isinstance(issued, datetime) and issued.tzinfo is not None

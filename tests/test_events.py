"""The event labels database (Stage 28).

Offline tests check rows, loaders and linking rules without the network or the database. The
database tests rebuild the real packs (deterministic, so the same table comes back) and use
event ids starting with `pytest:` for anything they add, removed afterwards.
"""

from datetime import UTC, date, datetime, timedelta

import h3
import pandas as pd
import pytest
import requests
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, OperationalError

import regions
from pipelines import events

MUMBAI = regions.load("mumbai")
HILLS = regions.load("uttarakhand_alaknanda")


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("network used in a test")

    monkeypatch.setattr(requests, "get", refuse)
    monkeypatch.setattr(requests.Session, "request", refuse)


def _row(**change):
    base = {"event_id": "x:1", "region_id": "mumbai", "hazard": "flood", "label": 1,
            "day": date(2024, 7, 8), "ward_id": "K-W", "source": "news",
            "source_url": "https://example.org/a"}  # fmt: skip
    return {**base, **change}


# --- Rows ------------------------------------------------------------------------------------


def test_a_good_row_passes():
    rows, rejected = events._check([_row()], MUMBAI)
    assert len(rows) == 1 and rejected == []


@pytest.mark.parametrize(
    ("change", "why"),
    [
        ({"source_url": None}, "needs a source a person can open"),
        ({"source_url": "see the newspaper"}, "is not a link"),
        ({"day": date.today() + timedelta(days=3)}, "day out of range"),
        ({"time_utc": datetime(2024, 7, 8, 9, 0)}, "must carry a time zone"),
        ({"ward_id": None}, "needs a point or a ward"),
        ({"lat": 19.0}, "lat and lon go together"),
        ({"hazard": "earthquake"}, "Input should be 'flood'"),
        ({"lat": 30.4, "lon": 79.5}, "outside the pack"),
    ],
)
def test_bad_rows_rejected_and_counted(change, why):
    rows, rejected = events._check([_row(**change)], MUMBAI)
    assert rows == [] and len(rejected) == 1
    assert why in rejected[0]


def test_ruled_out_days_need_no_link():
    rows, _ = events._check([_row(label=0, source_url=None, evidence="dry_day")], MUMBAI)
    assert len(rows) == 1


def test_ist_times_become_utc():
    assert events.ist_to_utc(date(2024, 7, 31), "19:30") == datetime(2024, 7, 31, 14, 0,
                                                                      tzinfo=UTC)  # fmt: skip
    assert events.ist_to_utc(date(2025, 9, 18), "03:00") == datetime(2025, 9, 17, 21, 30,
                                                                      tzinfo=UTC)  # fmt: skip


def test_coarse_means_more_than_5_km():
    fine = events.EventRow(**_row(lat=19.07, lon=72.87, accuracy_m=5000))
    coarse = events.EventRow(**_row(lat=19.07, lon=72.87, accuracy_m=10_000))
    ward_only = events.EventRow(**_row())
    assert (fine.coarse, coarse.coarse, ward_only.coarse) == (False, True, False)


# --- Loaders ---------------------------------------------------------------------------------


def test_flood_csv_rows_per_ward_with_stable_ids(tmp_path):
    path = tmp_path / "flood.csv"
    path.write_text(
        "date,ward_id,flooded,location,lat,lon,evidence,source_url,confidence,reviewed,notes\n"
        "2024-07-08,K-W,1,Andheri subway,19.119,72.846,news,https://example.org/a,medium,yes,\n"
        "2024-05-02,K-W,0,,,,dry_day,,medium,no,dry\n",
        encoding="utf-8",
    )
    first = events.flood_csv(MUMBAI, path)
    assert [r["label"] for r in first] == [1, 0]
    assert first[0]["ward_id"] == "K-W" and first[0]["lat"] == 19.119 and first[1]["lat"] is None
    assert [r["event_id"] for r in first] == [r["event_id"] for r in events.flood_csv(MUMBAI, path)]
    assert events.flood_csv(HILLS, path) == [], "ward tables belong to ward packs"


def test_hill_events_file_is_clean():
    raw = events.hill_csv(HILLS)
    rows, rejected = events._check(raw, HILLS)
    assert rejected == [] and len(rows) == len(raw) >= 8
    assert all(r.source_url.startswith("https://") for r in rows)
    assert all(r.reviewed is False for r in rows), "nobody on the team has checked them yet"
    assert events.hill_csv(MUMBAI) == []
    kedarnath = next(r for r in rows if r.hazard == "glof")
    assert kedarnath.day == date(2013, 6, 17)
    route = next(r for r in rows if r.day == date(2024, 7, 31))
    assert route.time_utc == datetime(2024, 7, 31, 14, 0, tzinfo=UTC)


def _glc_file(tmp_path):
    table = pd.DataFrame(
        {
            "event_id": [1, 2, 3, 4],
            "event_date": ["07/31/2024 07:30:00 PM", "06/17/2013 12:00:00 AM",
                           "08/01/2010 12:00:00 AM", "08/01/2010 12:00:00 AM"],
            "latitude": [30.68, 30.75, 30.5, 19.0],
            "longitude": [79.04, 79.06, 79.5, 72.85],
            "location_accuracy": ["1km", "25km", None, "exact"],
            "landslide_category": ["landslide", "snow_avalanche", "debris_flow", "landslide"],
            "landslide_trigger": ["rain", "snowfall_snowmelt", "rain", "rain"],
            "source_link": ["https://example.org/1", "https://example.org/2", None,
                            "https://example.org/4"],
            "event_title": ["a", "b", "c", "d"],
        }
    )  # fmt: skip
    path = tmp_path / "glc.csv"
    table.to_csv(path, index=False)
    return path


def test_glc_rows_keep_accuracy_and_category(tmp_path):
    raw = events.glc(HILLS, _glc_file(tmp_path))
    assert [r["event_id"] for r in raw] == ["glc:1", "glc:2", "glc:3"], "bbox filter"
    assert [r["accuracy_m"] for r in raw] == [1000.0, 25_000.0, 50_000.0]
    assert [r["hazard"] for r in raw] == ["landslide", "avalanche", "landslide"]
    rows, rejected = events._check(raw, HILLS)
    assert len(rows) == 2 and "glc:3" in rejected[0], "no source link, no event"
    assert [r.coarse for r in rows] == [False, True]


def test_coarse_events_link_only_their_query_cell():
    inside = h3.latlng_to_cell(30.75, 79.06, 5)
    rows = [
        events.EventRow(**_row(event_id="c", region_id="u", lat=30.75, lon=79.06,
                               accuracy_m=25_000, ward_id=None)),
        events.EventRow(**_row(event_id="f", region_id="u", lat=30.75, lon=79.06,
                               accuracy_m=1000, ward_id=None)),
        events.EventRow(**_row(event_id="o", region_id="u", lat=19.0, lon=72.85,
                               accuracy_m=25_000, ward_id=None)),
    ]  # fmt: skip
    assert events.coarse_links(rows, {inside}) == [{"event_id": "c", "cell_id": inside, "res": 5}]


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
        c.execute(text("DELETE FROM events WHERE event_id LIKE 'pytest:%'"))


@pytest.fixture(scope="module")
def built(db):
    out = {}
    for pack in (MUMBAI, HILLS):
        events.build.set_query_cells(pack.name)
        out[pack.name] = events.rebuild(pack, db)
    return out


def _all(db, sql, **params):
    with db.connect() as c:
        return c.execute(text(sql), params).fetchall()


def test_rebuild_twice_gives_the_same_table(db, built):
    before = _all(db, "SELECT event_id FROM events ORDER BY 1")
    links = _all(db, "SELECT count(*) FROM event_cells")[0][0]
    events.rebuild(HILLS, db)
    events.rebuild(MUMBAI, db)
    assert _all(db, "SELECT event_id FROM events ORDER BY 1") == before
    assert _all(db, "SELECT count(*) FROM event_cells")[0][0] == links


def test_test_reports_never_become_labels(db, built):
    test_ids = {f"report:{r[0]}" for r in _all(db, "SELECT id FROM citizen_reports WHERE is_test")}
    in_events = {r[0] for r in _all(db, "SELECT event_id FROM events WHERE source = 'reports'")}
    assert not test_ids & in_events
    assert not test_ids & {r["event_id"] for r in events.reports(MUMBAI, db)}


def test_zeros_come_only_from_ruled_out_rows(db, built):
    bad = _all(
        db,
        "SELECT count(*) FROM cell_day_labels WHERE label = 0 "
        "AND sources NOT IN ('flood_csv', 'reports')",
    )[0][0]
    assert bad == 0, "nothing turns 'no report' into 'no event'"


def test_an_event_beats_a_ruled_out_row_on_the_same_cell_day(db, built):
    cell = _all(db, "SELECT cell_id FROM region_cells rc JOIN cells c USING (cell_id) "
                    "WHERE rc.region_id = 'mumbai' AND c.res = 8 LIMIT 1")[0][0]  # fmt: skip
    day = date(1999, 1, 1)
    with db.begin() as c:
        for eid, label, url in (("pytest:yes", 1, "https://example.org/x"), ("pytest:no", 0, None)):
            c.execute(
                text("INSERT INTO events (event_id, region_id, hazard, label, day, ward_id, "
                     "source, source_url) VALUES (:e, 'mumbai', 'flood', :l, :d, 'A', "
                     "'pytest', :u)"),
                {"e": eid, "l": label, "d": day, "u": url},
            )  # fmt: skip
            c.execute(text("INSERT INTO event_cells VALUES (:e, :c, 8)"), {"e": eid, "c": cell})
    got = _all(db, "SELECT label, n_events FROM cell_day_labels WHERE cell_id = :c AND day = :d",
               c=cell, d=day)  # fmt: skip
    assert [tuple(r) for r in got] == [(1, 2)]


def test_database_refuses_an_event_without_a_source(db):
    with pytest.raises(IntegrityError), db.begin() as c:
        c.execute(
            text("INSERT INTO events (event_id, region_id, hazard, label, day, ward_id, source) "
                 "VALUES ('pytest:nosrc', 'mumbai', 'flood', 1, '2024-07-08', 'A', 'pytest')")
        )  # fmt: skip


def test_migration_004_recorded_once(db):
    n = _all(db, "SELECT count(*) FROM schema_migrations WHERE name = '004_events.sql'")[0][0]
    assert n == 1


# --- Data checks -----------------------------------------------------------------------------


def test_every_source_loaded_and_nothing_rejected(built):
    assert built["mumbai"]["flood_csv"]["rows"] > 60
    assert built["mumbai"]["glc"]["rows"] > 20
    assert built["uttarakhand_alaknanda"]["glc"]["rows"] > 60
    assert built["uttarakhand_alaknanda"]["hill_csv"]["rows"] >= 8
    for pack in built.values():
        assert all(info["rejected"] == 0 for info in pack.values())
        assert "blocked" in pack["gsi"] or pack["gsi"]["rows"] > 0


def test_hill_events_all_land_on_cells(db, built):
    assert "outside_area" not in built["uttarakhand_alaknanda"]["hill_csv"]
    kedarnath = _all(
        db,
        "SELECT count(*) FROM event_cells ec JOIN events e USING (event_id) "
        "WHERE e.source = 'hill_csv' AND e.hazard = 'glof' AND ec.res = 8",
    )[0][0]
    assert kedarnath >= 5, "a 5 km circle covers several res-8 cells"


def test_events_sit_inside_their_pack(db, built):
    outside = _all(
        db,
        "SELECT count(*) FROM events e JOIN regions r USING (region_id) "
        "WHERE e.geometry IS NOT NULL AND NOT ST_Intersects(e.geometry, r.bbox)",
    )[0][0]
    assert outside == 0

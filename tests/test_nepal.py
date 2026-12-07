"""Stage 30b: the Nepal pack, BIPAD incident labels and NASA IMERG rain.

Offline tests never touch the network (BIPAD pages and IMERG granules are faked); the
database tests check the built pack and its labels, and skip if the pack is not built.
"""

import dataclasses
import json
from datetime import date

import geopandas as gpd
import numpy as np
import pytest
import requests
import xarray as xr
from pydantic import ValidationError
from shapely.geometry import box
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

import regions
from api import regions_view
from pipelines import events, store
from pipelines.sources import bipad, imd_cells, imerg, osm_geofabrik, worldpop
from regions import boundaries

NEPAL = "nepal_bagmati"


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("network used in a test")

    monkeypatch.setattr(requests, "get", refuse)
    monkeypatch.setattr(requests.Session, "request", refuse)


@pytest.fixture
def tmp_data(monkeypatch, tmp_path):
    s = dataclasses.replace(store.settings, data_dir=tmp_path)
    for module in (store, bipad):
        monkeypatch.setattr(module, "settings", s)
    monkeypatch.setattr(bipad.catalog, "record", lambda *a, **k: None)
    return s


# --- The pack --------------------------------------------------------------------------------


def test_the_nepal_pack_is_research_only_and_has_no_imd():
    pack = regions.load(NEPAL)
    assert pack.country == "NPL" and pack.osm.geofabrik_zone == "nepal"
    assert "imd" not in pack.sources and "imerg" in pack.blocked_sources
    assert pack.languages == ["en"]
    assert NEPAL not in regions_view.LIVE, "warnings in Nepal are DHM's and NDRRMA's"
    names = [u.boundary_name for u in pack.layer("district").units]
    assert len(names) == 8 and "Rasuwa" in names and "Sindhupalchok" in names


def test_india_packs_default_to_india():
    assert {regions.load(n).country for n in regions.names() if n != NEPAL} == {"IND"}


@pytest.mark.parametrize(
    "unit, source",
    [
        ({"name": "X"}, "datameet_districts"),  # neither key
        ({"name": "X", "census": 5, "boundary_name": "X"}, "datameet_districts"),  # both
        ({"name": "X", "census": 5}, "geoboundaries"),  # wrong key for the source
        ({"name": "X", "boundary_name": "X"}, "datameet_districts"),
    ],
)
def test_a_district_is_named_the_way_its_source_names_it(unit, source):
    with pytest.raises(ValidationError):
        regions.AdminLayer(layer="district", source=source, units=[unit])


def test_geoboundary_units_match_by_name_with_short_ids(monkeypatch, tmp_path):
    path = tmp_path / "npl.geojson"
    gpd.GeoDataFrame(
        {"shapeName": ["Rasuwa", "Kabherepalanchok"]},
        geometry=[box(85.0, 28.0, 85.5, 28.3), box(85.4, 27.4, 85.9, 27.8)],
        crs=4326,
    ).to_file(path, driver="GeoJSON")
    monkeypatch.setattr(boundaries, "fetch_geoboundaries", lambda country: path)
    units = [regions.DistrictUnit(boundary_name="Kabherepalanchok", name="Kavrepalanchok")]
    table = boundaries.geoboundary_units("NPL", units)
    assert table["unit_id"].tolist() == ["NP-Kavrepalancho"]  # unit_id is varchar(16)
    assert table["census_state"].isna().all()
    with pytest.raises(ValueError, match="not found once"):
        boundaries.geoboundary_units("NPL", [regions.DistrictUnit(boundary_name="Y", name="Y")])


def test_country_picks_the_osm_extract_and_population_file():
    assert (
        osm_geofabrik.zone_url("nepal") == "https://download.geofabrik.de/asia/nepal-latest.osm.pbf"
    )
    assert osm_geofabrik.zone_url("western-zone").endswith(
        "/india/western-zone/western-zone-latest.osm.pbf"
    )
    assert worldpop.url("NPL").endswith(
        "/2025/NPL/v1/100m/constrained/npl_pop_2025_CN_100m_R2025A_v1.tif"
    )
    assert worldpop.URL == worldpop.url("IND") and worldpop.FILE.startswith("ind_pop_2025")


def test_imd_is_never_sampled_outside_india():
    with pytest.raises(ValueError, match="India only"):
        imd_cells.ingest(regions.load(NEPAL), None, date(2024, 6, 1), date(2024, 6, 30))


# --- BIPAD -----------------------------------------------------------------------------------


def _incident(i, lon=85.5, lat=27.8, verified=True, approved=True, on="2024-09-28T00:00:00+05:45"):
    return {
        "id": i,
        "title": f"Landslide {i}",
        "point": {"type": "Point", "coordinates": [lon, lat]},
        "verified": verified,
        "approved": approved,
        "incidentOn": on,
        "source": "nepal_police",
    }


def test_bipad_rows_keep_verified_incidents_in_the_pack():
    found = {
        17: [
            _incident(1),
            _incident(2, verified=False),
            _incident(3, lon=80.0),
            {**_incident(4), "point": None},
            _incident(5, approved=False),
        ],
        11: [_incident(6, on="2021-06-15T00:00:00+05:45")],
        26: [_incident(7, on="2025-07-08T00:00:00+05:45")],
    }
    rows = bipad.rows(regions.load(NEPAL), found)
    assert [(r["event_id"], r["hazard"], r["day"]) for r in rows] == [
        ("bipad:1", "landslide", date(2024, 9, 28)),  # the Nepal date as given, not shifted to IST
        ("bipad:6", "flood", date(2021, 6, 15)),
        ("bipad:7", "glof", date(2025, 7, 8)),
    ]
    assert rows[0]["source_url"] == "https://bipadportal.gov.np/api/v1/incident/1/"
    assert rows[0]["accuracy_m"] == 1000.0
    good, rejected = events._check(rows, regions.load(NEPAL))
    assert len(good) == 3 and not rejected


def test_bipad_never_labels_an_india_pack(monkeypatch):
    monkeypatch.setattr(bipad, "fetch", lambda: pytest.fail("fetched for an India pack"))
    assert bipad.rows(regions.load("sikkim")) == []  # Sikkim's bbox reaches into east Nepal


def test_bipad_fetch_pages_and_saves_once(tmp_data, monkeypatch):
    calls = []

    class Resp:
        def __init__(self, body):
            self.body = body

        def json(self):
            return self.body

    def get(url, params, timeout):
        calls.append(params)
        n = 2 if params["offset"] == 0 else 1
        return Resp({"results": [_incident(params["offset"] + k) for k in range(n)]})

    monkeypatch.setattr(bipad, "PAGE", 2)
    paths = bipad.fetch(get=get)
    assert len(paths) == 3 and len(calls) == 6  # two pages per hazard
    assert len(json.loads(paths[0].read_text(encoding="utf-8"))["results"]) == 3
    assert bipad.fetch(get=lambda *a, **k: pytest.fail("fetched twice")) == paths
    assert store.MANIFEST in {p.name for p in tmp_data.raw_dir.iterdir()}


# --- IMERG -----------------------------------------------------------------------------------


def _day(values, lon0=84.55, lat0=27.25):
    """A daily file in the V07 layout: precipitation(time, lon, lat), mm/day."""
    lon = np.round(lon0 + 0.1 * np.arange(values.shape[0]), 2)
    lat = np.round(lat0 + 0.1 * np.arange(values.shape[1]), 2)
    return xr.Dataset(
        {"precipitation": (("time", "lon", "lat"), values[None])},
        coords={"time": [np.datetime64("2024-09-27")], "lon": lon, "lat": lat},
    )


def test_imerg_is_blocked_without_an_earthdata_login(monkeypatch):
    for key in ("EARTHDATA_TOKEN", "EARTHDATA_USERNAME", "EARTHDATA_PASSWORD"):
        monkeypatch.delenv(key, raising=False)
    assert not imerg.credentials()
    out = imerg.ingest(regions.load(NEPAL), None, date(2024, 9, 27), date(2024, 9, 28))
    assert "EARTHDATA_TOKEN" in out["blocked"]


def test_imerg_cut_and_sample_take_the_nearest_pixel():
    values = np.arange(20 * 14, dtype="float32").reshape(20, 14)
    values[0, 0], values[1, 0] = -9999.9, 5000.0
    rain = imerg.cut(_day(values), (84.55, 27.3, 85.5, 28.0))
    assert rain.dims == ("lat", "lon") and float(rain["lon"].min()) >= 84.45
    rows = imerg.sample(
        rain,
        {"a": (27.25, 84.55), "b": (27.25, 84.65), "c": (27.66, 84.94)},
        date(2024, 9, 27),
        "imerg",
    )
    assert [r["rain_mm"] for r in rows] == [None, None, float(values[4, 4])]
    assert {r["source"] for r in rows} == {"imerg"} and rows[0]["day"] == date(2024, 9, 27)


def test_imerg_late_run_only_fills_days_the_final_run_lacks(monkeypatch, tmp_path):
    def granule(day):
        return {
            "umm": {
                "TemporalExtent": {"RangeDateTime": {"BeginningDateTime": f"{day}T00:00:00Z"}},
                "GranuleUR": f"g{day}",
            }
        }

    class Api:
        def search_data(self, short_name, version, temporal):
            days = {"GPM_3IMERGDF": ["2024-09-27"], "GPM_3IMERGDL": ["2024-09-27", "2024-09-28"]}
            return [granule(d) for d in days[short_name]]

        def download(self, granules, local_path):
            path = f"{local_path}/{granules[0]['umm']['GranuleUR']}.nc4"
            _day(np.full((20, 14), 7.0, dtype="float32")).to_netcdf(path)
            return [path]

    saved, upserted = [], []
    monkeypatch.setattr(
        imerg, "window_path", lambda pack, source, day: tmp_path / f"{source}_{day}.nc"
    )
    monkeypatch.setattr(
        imerg.store,
        "write_raw",
        lambda src, day, name, body, url: saved.append(name) or (tmp_path / name).write_bytes(body),
    )
    monkeypatch.setattr(imerg.build, "query_cells", lambda name: {"q": (27.7, 85.3)})
    monkeypatch.setattr(
        imerg.series, "upsert", lambda eng, table, rows: upserted.extend(rows) or len(rows)
    )
    monkeypatch.setattr(imerg.catalog, "record", lambda *a, **k: None)
    out = imerg.ingest(regions.load(NEPAL), None, date(2024, 9, 27), date(2024, 9, 28), api=Api())
    assert saved == ["imerg_2024-09-27.nc", "imerg_late_2024-09-28.nc"]
    assert [(r["source"], r["day"], r["rain_mm"]) for r in upserted] == [
        ("imerg", date(2024, 9, 27), 7.0),
        ("imerg_late", date(2024, 9, 28), 7.0),
    ]
    assert out["days"] == 2 and out["late_run_days"] == 1


# --- Database: the built pack ----------------------------------------------------------------


@pytest.fixture(scope="module")
def db():
    from api.db import engine

    try:
        with engine.connect() as c:
            built = c.execute(
                text("SELECT count(*) FROM region_cells WHERE region_id = :r"), {"r": NEPAL}
            ).scalar()
    except OperationalError:
        pytest.skip("database not running")
    if not built:
        pytest.skip(f"run python -m regions.build --region {NEPAL}")
    return engine


def test_the_pack_covers_the_eight_districts(db):
    with db.connect() as c:
        units, cells, km2 = c.execute(
            text(
                "SELECT count(DISTINCT ca.unit_id), count(DISTINCT c.cell_id), "
                "round(sum(c.area_km2 * c.land_share)) FROM cells c "
                "JOIN region_cells rc USING (cell_id) "
                "JOIN cell_admin ca ON ca.cell_id = c.cell_id AND ca.region_id = rc.region_id "
                "AND ca.is_primary WHERE rc.region_id = :r AND c.res = 8"
            ),
            {"r": NEPAL},
        ).one()
    assert units == 8
    assert 8500 < km2 < 9800, "about 9,160 km2 of districts"
    assert cells > 10_000


def test_recent_nepal_landslides_are_labelled(db):
    with db.connect() as c:
        rows = dict(
            c.execute(
                text(
                    "SELECT extract(year FROM day)::int, count(*) FROM events WHERE region_id = :r "
                    "AND source = 'bipad' AND hazard = 'landslide' GROUP BY 1"
                ),
                {"r": NEPAL},
            ).fetchall()
        )
        unlinked_inside = c.execute(
            text(
                "SELECT count(*) FROM events e WHERE e.region_id = :r AND e.source = 'bipad' "
                "AND EXISTS (SELECT 1 FROM admin_units u WHERE u.region_id = e.region_id "
                "AND ST_Intersects(u.geometry, e.geometry)) "
                "AND NOT EXISTS (SELECT 1 FROM event_cells ec WHERE ec.event_id = e.event_id)"
            ),
            {"r": NEPAL},
        ).scalar()
        india = c.execute(
            text("SELECT count(*) FROM events WHERE source = 'bipad' AND region_id <> :r"),
            {"r": NEPAL},
        ).scalar()
    if not rows:
        pytest.skip(f"run python -m pipelines.events --region {NEPAL}")
    assert sum(n for y, n in rows.items() if y >= 2018) > 100, "the point: labels after 2017"
    assert unlinked_inside == 0, "every incident inside the districts is on the pack's cells"
    assert india == 0

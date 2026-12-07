"""Inputs for the harness, read only: the live database inside READ ONLY transactions, the
replay database for the stored forecast replays (lead time). Nothing here writes anywhere."""

from contextlib import contextmanager
from functools import lru_cache

import pandas as pd
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from replay import db as replay_db


@contextmanager
def live():
    with replay_db.read_live() as conn:
        yield conn


def _frame(conn, sql: str, params: dict, columns: list[str]) -> pd.DataFrame:
    return pd.DataFrame(conn.execute(text(sql), params).fetchall(), columns=columns)


def events(conn) -> pd.DataFrame:
    """Every labelled event (label 1): pack, id, day, kind, source, title."""
    return _frame(
        conn,
        "SELECT region_id, event_id, day, hazard AS kind, source, title FROM events "
        "WHERE label = 1 ORDER BY region_id, day, event_id",
        {},
        ["region_id", "event_id", "day", "kind", "source", "title"],
    )


def event_cells(conn, region: str) -> pd.DataFrame:
    """The res-8 cells each labelled event touched (coarse events: every res-8 cell of their
    res-5 query cell in the pack), as in replay.run.event_days but keeping the event id."""
    return _frame(
        conn,
        "SELECT e.event_id, e.day, e.hazard, ec.cell_id FROM events e JOIN event_cells ec "
        "USING (event_id) WHERE e.region_id = :r AND e.label = 1 AND e.day IS NOT NULL "
        "AND ec.res = 8 "
        "UNION SELECT e.event_id, e.day, e.hazard, c.cell_id FROM events e "
        "JOIN event_cells ec USING (event_id) JOIN cells c ON c.query_cell = ec.cell_id "
        "AND c.res = 8 JOIN region_cells rc ON rc.cell_id = c.cell_id "
        "AND rc.region_id = e.region_id "
        "WHERE e.region_id = :r AND e.label = 1 AND e.day IS NOT NULL AND ec.res = 5",
        {"r": region},
        ["event_id", "day", "kind", "cell_id"],
    )


def ruled_out(conn, region: str) -> pd.DataFrame:
    """Cell-days a source ruled out (label 0 and no event): Mumbai's dry flood days."""
    return _frame(
        conn,
        "SELECT cell_id, day, hazard AS kind FROM cell_day_labels "
        "WHERE region_id = :r AND res = 8 AND label = 0",
        {"r": region},
        ["cell_id", "day", "kind"],
    )


def cells(conn, region: str) -> pd.DataFrame:
    """The pack's res-8 cells with what the rules use, and the Mumbai ward each mostly lies in."""
    return _frame(
        conn,
        "SELECT c.cell_id, c.query_cell, c.hand_p10_m, c.slope_mean_deg, "
        "coalesce(c.population, 0), ca.unit_id FROM cells c "
        "JOIN region_cells rc USING (cell_id) "
        "LEFT JOIN cell_admin ca ON ca.cell_id = c.cell_id AND ca.region_id = rc.region_id "
        "AND ca.layer = 'ward' AND ca.is_primary "
        "WHERE rc.region_id = :r AND c.res = 8",
        {"r": region},
        ["cell_id", "query_cell", "hand_p10_m", "slope_mean_deg", "population", "ward_id"],
    )


def imd(conn, query_cells: list[str]) -> pd.DataFrame:
    """IMD daily rain per query cell. `day` is the IMD day: the 24 h ending 08:30 IST on it."""
    return _frame(
        conn,
        "SELECT query_cell, day, rain_mm FROM rain_daily WHERE source = 'imd' "
        "AND query_cell = ANY(:q)",
        {"q": query_cells},
        ["query_cell", "day", "rain_mm"],
    )


def era5(conn, query_cells: list[str]) -> pd.DataFrame:
    """ERA5 rain per query cell and IST calendar day (an hour belongs to the day it ends in,
    as replay.rain), with the number of hours present."""
    return _frame(
        conn,
        "SELECT query_cell, ((time - interval '1 microsecond') AT TIME ZONE 'Asia/Kolkata')::date "
        "AS day, sum(precip_mm), count(precip_mm) FROM weather_hourly WHERE source = 'era5' "
        "AND query_cell = ANY(:q) GROUP BY 1, 2",
        {"q": query_cells},
        ["query_cell", "day", "rain_mm", "hours"],
    )


@lru_cache(maxsize=1)
def stored_replays() -> pd.DataFrame:
    """The Stage 29 event replays (non-synthetic): level on the event's cells by lead."""
    cols = [
        "region_id",
        "event_day",
        "hazard",
        "lead_days",
        "mode",
        "max_level",
        "cells_orange",
        "event_cells",
        "pack_orange",
    ]
    try:
        with replay_db.engine().connect() as conn:
            return _frame(
                conn,
                "SELECT e.region_id, e.event_day, e.hazard, e.lead_days, r.mode, e.max_level, "
                "e.cells_orange, e.event_cells, e.pack_orange FROM event_replays e "
                "JOIN replay_runs r USING (run_id) WHERE NOT r.synthetic",
                {},
                cols,
            )
    except (OperationalError, RuntimeError):
        return pd.DataFrame(columns=cols)

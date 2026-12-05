"""Run one replay, or every labelled event, and store the result in the replay database.

A replay at issue time T for a pack: for each query cell, rain per IST day from the day of T
for DAYS_AHEAD days (observed up to T, forecast after it, from the latest run issued by
T - 6 h), plus the two days before for the landslide's three-day rain; then the baseline level
per res-8 cell and hazard. Only yellow and above are stored (green = no row).

Event replays: each labelled event day (Stage 28 `events`, label 1) is replayed as issued at
00:00 IST on that day and 1 and 2 days before. Lead time = the largest lead at which the
event's cells were orange or red, with every shorter lead also orange or red (Stage 7 rule).
Events whose earliest replay is before FORECAST_FROM have no archived run: they are replayed
in 'observed_as_forecast' mode (Stage 29b), at lead 0 only (every lead would read the same
observed rain), and only when ERA5 holds every hour of the window; the others are skipped.
"""

import hashlib
from datetime import date, datetime, timedelta

import pandas as pd
from sqlalchemy import text

from replay import baseline, db, rain, synthetic

DAYS_AHEAD = 3
LEADS = (0, 1, 2)
MODEL = "ecmwf_ifs"
FORECAST_FROM = date(2024, 5, 1)  # first Single Runs month for MODEL
HAZARDS = {"flood": "flood", "flash_flood": "flood", "glof": "flood", "landslide": "landslide"}


class NoForecast(RuntimeError):
    pass


def run_id(region: str, issued: datetime, mode: str, scale: float, shift_days: int,
           shift_dir: str | None) -> str:  # fmt: skip
    key = f"{region}|{issued.isoformat()}|{mode}|{scale:g}|{shift_days}|{shift_dir}"
    return hashlib.sha1(key.encode()).hexdigest()[:24]


# --- Inputs from the live database (read only) ----------------------------------------------


def pack_cells(conn, region: str) -> pd.DataFrame:
    return pd.DataFrame(
        conn.execute(
            text(
                "SELECT c.cell_id, c.query_cell, c.hand_p10_m, c.slope_mean_deg FROM cells c "
                "JOIN region_cells rc USING (cell_id) WHERE rc.region_id = :r AND c.res = 8"
            ),
            {"r": region},
        ).fetchall(),
        columns=["cell_id", "query_cell", "hand_p10_m", "slope_mean_deg"],
    )


def latest_run(conn, query_cells: list[str], issued: datetime, model: str = MODEL):
    return conn.execute(
        text(
            "SELECT max(run_time) FROM forecast_runs WHERE model = :m AND run_time <= :t "
            "AND query_cell = ANY(:q)"
        ),
        {"m": model, "t": rain.forecast_cutoff(issued), "q": query_cells},
    ).scalar()


def observed_hours(conn, query_cells, start: datetime, end: datetime) -> pd.DataFrame:
    rows = conn.execute(
        text(
            "SELECT query_cell, time, precip_mm FROM weather_hourly WHERE source = 'era5' "
            "AND query_cell = ANY(:q) AND time > :s AND time <= :e"
        ),
        {"q": query_cells, "s": start, "e": end},
    ).fetchall()
    return pd.DataFrame(rows, columns=["query_cell", "time", "precip_mm"])


def forecast_hours(conn, query_cells, run_time: datetime, model: str = MODEL) -> pd.DataFrame:
    rows = conn.execute(
        text(
            "SELECT query_cell, valid_time, precip_mm FROM forecast_runs WHERE model = :m "
            "AND run_time = :r AND query_cell = ANY(:q)"
        ),
        {"m": model, "r": run_time, "q": query_cells},
    ).fetchall()
    return pd.DataFrame(rows, columns=["query_cell", "time", "precip_mm"])


# --- One replay ------------------------------------------------------------------------------


def levels(cells: pd.DataFrame, by_day: pd.DataFrame, hazards: set[str]) -> pd.DataFrame:
    """Baseline levels per res-8 cell, hazard and day (pure). Only levels >= 1 are returned."""
    merged = cells.merge(by_day, on="query_cell")
    out = []
    if "flood" in hazards:
        lv = baseline.flood_level(merged["rain_mm"], merged["hand_p10_m"])
        out.append(merged.assign(hazard="flood", level=lv, rain3_mm=None))
    if "landslide" in hazards:
        lv = baseline.landslide_level(merged["rain3_mm"], merged["slope_mean_deg"])
        out.append(merged.assign(hazard="landslide", level=lv, rain_mm=None))
    if not out:
        return pd.DataFrame(columns=["cell_id", "hazard", "day", "level", "rain_mm", "rain3_mm"])
    table = pd.concat(out, ignore_index=True)
    table = table[table["level"] > 0]
    return table[["cell_id", "hazard", "day", "level", "rain_mm", "rain3_mm"]]


def replay(pack, issued: datetime, *, mode: str = "forecast", scale: float = 1.0,
           shift_days: int = 0, shift_dir: str | None = None) -> dict:  # fmt: skip
    """Run and store one replay. Returns a summary. Re-running replaces the same run."""
    if issued.tzinfo is None:
        raise ValueError("the issue time needs a time zone")
    if mode not in ("forecast", "observed_as_forecast"):
        raise ValueError(f"unknown mode {mode}")
    first = rain.ist_day(issued + timedelta(microseconds=1))
    days = [first + timedelta(days=i) for i in range(DAYS_AHEAD)]
    window = [first - timedelta(days=2), first - timedelta(days=1), *days]
    start = rain.ist_day_start(window[0])
    end = rain.ist_day_start(days[-1] + timedelta(days=1))
    with db.read_live() as conn:
        cells = pack_cells(conn, pack.name)
        queries = sorted(cells["query_cell"].dropna().unique())
        if not queries:
            raise RuntimeError(f"{pack.name}: no query cells; run python -m pipelines.events")
        horizon = issued if mode == "forecast" else end
        obs = observed_hours(conn, queries, start - timedelta(days=shift_days), horizon)
        run_time = None
        if mode == "forecast":
            run_time = latest_run(conn, queries, issued)
            if run_time is None:
                raise NoForecast(f"no {MODEL} run issued by {rain.forecast_cutoff(issued)}")
            fc = forecast_hours(conn, queries, run_time)
        else:
            fc = obs[obs["time"] > issued]
    if shift_days:
        obs, fc = synthetic.shift_time(obs, shift_days), synthetic.shift_time(fc, shift_days)
    if shift_dir:
        obs, fc = synthetic.shift_space(obs, shift_dir), synthetic.shift_space(fc, shift_dir)
    if scale != 1:
        obs, fc = synthetic.scale(obs, scale), synthetic.scale(fc, scale)
    by_day = rain.three_day(rain.daily(obs, fc, issued, window), window)
    hazards = {h for h in pack.hazards if h in ("flood", "landslide")}
    risk = levels(cells, by_day[by_day["day"].isin(days)], hazards)
    rid = run_id(pack.name, issued, mode, scale, shift_days, shift_dir)
    store(rid, pack.name, issued, mode, run_time, scale, shift_days, shift_dir, by_day, risk)
    counts = risk.groupby(["hazard", "day", "level"]).size()
    return {
        "run_id": rid,
        "forecast_run": run_time.isoformat() if run_time else None,
        "missing_hours": int(by_day[by_day["day"].isin(days)]["missing_hours"].sum()),
        "cells": {f"{h} {d} L{lv}": int(n) for (h, d, lv), n in counts.items()},
    }


def store(rid, region, issued, mode, run_time, scale, shift_days, shift_dir, by_day, risk):
    synthetic_ = scale != 1 or shift_days != 0 or shift_dir is not None
    with db.engine().begin() as conn:
        # Update the run in place: deleting it would cascade to event summaries that cite it.
        conn.execute(
            text(
                "INSERT INTO replay_runs (run_id, region_id, issued_at, mode, model, "
                "forecast_run, scale, shift_days, shift_dir, synthetic) VALUES (:r, :g, :i, :m, "
                ":model, :f, :s, :sd, :dir, :syn) ON CONFLICT (run_id) DO UPDATE SET "
                "forecast_run = EXCLUDED.forecast_run, created_at = now()"
            ),
            {"r": rid, "g": region, "i": issued, "m": mode,
             "model": MODEL if mode == "forecast" else None, "f": run_time, "s": scale,
             "sd": shift_days, "dir": shift_dir, "syn": synthetic_},
        )  # fmt: skip
        conn.execute(text("DELETE FROM query_rain WHERE run_id = :r"), {"r": rid})
        conn.execute(text("DELETE FROM cell_risk WHERE run_id = :r"), {"r": rid})
        conn.execute(
            text(
                "INSERT INTO query_rain (run_id, query_cell, day, observed_mm, forecast_mm, "
                "missing_hours) VALUES (:r, :query_cell, :day, :observed_mm, :forecast_mm, "
                ":missing_hours)"
            ),
            [{"r": rid, **row} for row in by_day[
                ["query_cell", "day", "observed_mm", "forecast_mm", "missing_hours"]
            ].to_dict("records")],
        )  # fmt: skip
        if len(risk):
            conn.execute(
                text(
                    "INSERT INTO cell_risk (run_id, cell_id, hazard, day, level, rain_mm, "
                    "rain3_mm) VALUES (:r, :cell_id, :hazard, :day, :level, :rain_mm, :rain3_mm)"
                ),
                [{"r": rid, **{k: (None if pd.isna(v) else v) for k, v in row.items()}}
                 for row in risk.to_dict("records")],
            )  # fmt: skip


# --- Events ----------------------------------------------------------------------------------


def event_days(conn, region: str, since: date) -> pd.DataFrame:
    """Labelled event days of a pack (label 1) with the res-8 cells they touched; coarse events
    count as every res-8 cell of their query cell."""
    rows = conn.execute(
        text(
            "SELECT e.day, e.hazard, ec.cell_id FROM events e JOIN event_cells ec USING "
            "(event_id) WHERE e.region_id = :r AND e.label = 1 AND e.day >= :s AND ec.res = 8 "
            "UNION SELECT e.day, e.hazard, c.cell_id FROM events e JOIN event_cells ec USING "
            "(event_id) JOIN cells c ON c.query_cell = ec.cell_id AND c.res = 8 "
            "JOIN region_cells rc ON rc.cell_id = c.cell_id AND rc.region_id = e.region_id "
            "WHERE e.region_id = :r AND e.label = 1 AND e.day >= :s AND ec.res = 5"
        ),
        {"r": region, "s": since},
    ).fetchall()
    table = pd.DataFrame(rows, columns=["day", "hazard", "cell_id"])
    table["hazard"] = table["hazard"].map(HAZARDS)
    return table.dropna(subset=["hazard"]).drop_duplicates()


def era5_complete(conn, query_cells, start: datetime, end: datetime) -> bool:
    """True when ERA5 has rain for every query cell and hour in (start, end]."""
    hours = int((end - start).total_seconds() // 3600)
    n = conn.execute(
        text(
            "SELECT count(precip_mm) FROM weather_hourly WHERE source = 'era5' "
            "AND query_cell = ANY(:q) AND time > :s AND time <= :e"
        ),
        {"q": list(query_cells), "s": start, "e": end},
    ).scalar()
    return n == hours * len(query_cells)


def event_mode(day: date) -> str:
    """Forecast mode when the earliest issue day is in the Single Runs archive."""
    return (
        "forecast" if day - timedelta(days=max(LEADS)) >= FORECAST_FROM else "observed_as_forecast"
    )


def window(day: date) -> tuple[datetime, datetime]:
    """The hours every lead of an event day reads: two days before the earliest issue day to
    the end of the latest forecast day."""
    first = day - timedelta(days=max(LEADS))
    return rain.ist_day_start(first - timedelta(days=2)), rain.ist_day_start(
        day + timedelta(days=DAYS_AHEAD)
    )


def lead_time(orange_by_lead: dict[int, bool]) -> int | None:
    """The largest lead with orange or red at it and at every shorter lead; None if not even
    on the day itself."""
    best = None
    for lead in sorted(orange_by_lead):
        if not orange_by_lead[lead]:
            break
        best = lead
    return best


def replay_events(pack, since: date = date(2000, 1, 1)) -> pd.DataFrame:
    with db.read_live() as conn:
        found = event_days(conn, pack.name, since)
        queries = sorted(pack_cells(conn, pack.name)["query_cell"].dropna().unique())
        modes = {}
        for day in sorted(found["day"].unique()):
            mode = event_mode(day)
            if mode == "observed_as_forecast" and not era5_complete(conn, queries, *window(day)):
                mode = None  # no archived run and no complete ERA5 window
            modes[day] = mode
    rows = []
    for (day, hazard), group in found.groupby(["day", "hazard"]):
        cells = set(group["cell_id"])
        mode = modes[day]
        if mode is None:
            note = "skipped: ERA5 not loaded for the window"
            rows.append({"event_day": day, "hazard": hazard, "lead_days": None, "run_id": None,
                         "mode": None, "note": note})  # fmt: skip
            continue
        for lead in LEADS if mode == "forecast" else (0,):
            issued = rain.ist_day_start(day - timedelta(days=lead))
            try:
                info = replay(pack, issued, mode=mode)
            except NoForecast as exc:
                rows.append({"event_day": day, "hazard": hazard, "lead_days": lead,
                             "run_id": None, "mode": mode, "note": str(exc)})  # fmt: skip
                continue
            with db.engine().connect() as conn:
                risk = pd.DataFrame(
                    conn.execute(
                        text("SELECT cell_id, level FROM cell_risk WHERE run_id = :r "
                             "AND hazard = :h AND day = :d"),
                        {"r": info["run_id"], "h": hazard, "d": day},
                    ).fetchall(),
                    columns=["cell_id", "level"],
                )  # fmt: skip
            on_event = risk[risk["cell_id"].isin(cells)]
            rows.append({
                "event_day": day, "hazard": hazard, "lead_days": lead, "run_id": info["run_id"],
                "mode": mode, "event_cells": len(cells),
                "max_level": int(on_event["level"].max()) if len(on_event) else 0,
                "cells_orange": int((on_event["level"] >= 2).sum()),
                "pack_orange": int((risk["level"] >= 2).sum()),
            })  # fmt: skip
    table = pd.DataFrame(rows)
    stored = table.dropna(subset=["run_id"]) if len(table) else table
    with db.engine().begin() as conn:
        conn.execute(text("DELETE FROM event_replays WHERE region_id = :g"), {"g": pack.name})
        if len(stored):
            conn.execute(
                text(
                    "INSERT INTO event_replays (region_id, event_day, hazard, lead_days, run_id, "
                    "event_cells, max_level, cells_orange, pack_orange) VALUES (:g, :event_day, "
                    ":hazard, :lead_days, :run_id, :event_cells, :max_level, :cells_orange, "
                    ":pack_orange)"
                ),
                [{"g": pack.name, **r} for r in stored[[
                    "event_day", "hazard", "lead_days", "run_id", "event_cells", "max_level",
                    "cells_orange", "pack_orange",
                ]].to_dict("records")],
            )  # fmt: skip
    return table

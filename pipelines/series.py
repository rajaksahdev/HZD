"""Writing dated values per query cell (Stage 27a): one upsert for every dated source.

The tables (`weather_hourly`, `rain_daily`, `forecast_runs`, `river_discharge`) are created by
api/migrations/003_weather.sql. Writing the same rows again replaces them, so an ingest that
stopped halfway can simply be run again.
"""

from sqlalchemy import text

TABLES = {  # table -> (key columns, value columns)
    "weather_hourly": (
        ("source", "query_cell", "time"),
        ("precip_mm", "temp_c", "rh_pct", "wind_ms"),
    ),
    "rain_daily": (("source", "query_cell", "day"), ("rain_mm",)),
    "forecast_runs": (
        ("model", "run_time", "query_cell", "valid_time"),
        ("precip_mm", "temp_c"),
    ),
    "river_discharge": (("source", "query_cell", "day"), ("discharge_m3s",)),
    "forecast_member_days": (  # Stage 33, api/migrations/005_ensemble.sql
        ("model", "run_time", "member", "query_cell", "day"),
        ("rain_mm",),
    ),
}
BATCH = 20_000


def upsert(engine, table: str, rows: list[dict]) -> int:
    keys, values = TABLES[table]
    cols = (*keys, *values)
    sql = text(
        f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join(':' + c for c in cols)}) "
        f"ON CONFLICT ({', '.join(keys)}) DO UPDATE SET "
        + ", ".join(f"{c} = EXCLUDED.{c}" for c in values)
    )
    for i in range(0, len(rows), BATCH):
        with engine.begin() as conn:
            conn.execute(sql, rows[i : i + BATCH])
    return len(rows)

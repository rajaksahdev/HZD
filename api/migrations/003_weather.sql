-- Stage 27a: dated weather and river values, one series per query cell (H3 res 5), read by the
-- res-7/8 cells inside it. Additive. Run once by api.db.init_db().

-- The res-5 cell whose weather a res-7/8 cell uses (filled by regions.build.set_query_cells).
ALTER TABLE cells ADD COLUMN IF NOT EXISTS query_cell varchar(16);
CREATE INDEX IF NOT EXISTS cells_query_cell_ix ON cells (query_cell);

-- Hourly reanalysis (ERA5 through Open-Meteo), UTC. precip_mm is the sum over the hour that
-- ends at `time`; the other values are at `time`.
CREATE TABLE IF NOT EXISTS weather_hourly (
    source      varchar(24) NOT NULL,
    query_cell  varchar(16) NOT NULL,
    time        timestamptz NOT NULL,
    precip_mm   real CHECK (precip_mm >= 0),
    temp_c      real,
    rh_pct      real CHECK (rh_pct BETWEEN 0 AND 100),
    wind_ms     real CHECK (wind_ms >= 0),
    PRIMARY KEY (source, query_cell, time)
);

-- Daily rain. IMD's day ends at 03:00 UTC (08:30 IST) on `day`.
CREATE TABLE IF NOT EXISTS rain_daily (
    source      varchar(24) NOT NULL,
    query_cell  varchar(16) NOT NULL,
    day         date NOT NULL,
    rain_mm     real CHECK (rain_mm >= 0),
    PRIMARY KEY (source, query_cell, day)
);

-- Archived forecasts from one model run (Open-Meteo Single Runs).
CREATE TABLE IF NOT EXISTS forecast_runs (
    model       varchar(32) NOT NULL,
    run_time    timestamptz NOT NULL,
    query_cell  varchar(16) NOT NULL,
    valid_time  timestamptz NOT NULL,
    precip_mm   real CHECK (precip_mm >= 0),
    temp_c      real,
    PRIMARY KEY (model, run_time, query_cell, valid_time)
);

-- Daily river discharge (GloFAS): the largest river through each query cell.
CREATE TABLE IF NOT EXISTS river_discharge (
    source      varchar(24) NOT NULL,
    query_cell  varchar(16) NOT NULL,
    day         date NOT NULL,
    discharge_m3s real CHECK (discharge_m3s >= 0),
    PRIMARY KEY (source, query_cell, day)
);

-- Every res-7/8 cell with the weather of its query cell.
CREATE OR REPLACE VIEW cell_weather_hourly AS
SELECT c.cell_id, c.res, w.source, w.time, w.precip_mm, w.temp_c, w.rh_pct, w.wind_ms
FROM cells c
JOIN weather_hourly w ON w.query_cell = c.query_cell;

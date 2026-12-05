-- Stage 29a: the replay database (hazardlens_replay). Everything in it is TEST: replays,
-- event summaries and synthetic scenarios never reach the live database or a model's training.

CREATE TABLE IF NOT EXISTS replay_runs (
    run_id          varchar(24) PRIMARY KEY,           -- hash of region, issue time and settings
    region_id       varchar(32) NOT NULL,
    issued_at       timestamptz NOT NULL,              -- the moment the replay pretends it is
    mode            varchar(24) NOT NULL
        CHECK (mode IN ('forecast', 'observed_as_forecast')),
    model           varchar(32),                       -- forecast model (mode 'forecast')
    forecast_run    timestamptz,                       -- the run used: issued at least 6 h before
    scale           real NOT NULL DEFAULT 1 CHECK (scale > 0),
    shift_days      smallint NOT NULL DEFAULT 0 CHECK (shift_days >= 0),
    shift_dir       varchar(2),
    synthetic       boolean NOT NULL,
    is_test         boolean NOT NULL DEFAULT true CHECK (is_test),
    created_at      timestamptz NOT NULL DEFAULT now(),
    CHECK (synthetic = (scale <> 1 OR shift_days <> 0 OR shift_dir IS NOT NULL))
);

-- Rain per query cell and IST day as the replay saw it: observed up to the issue time, forecast
-- after it.
CREATE TABLE IF NOT EXISTS query_rain (
    run_id         varchar(24) NOT NULL REFERENCES replay_runs ON DELETE CASCADE,
    query_cell     varchar(16) NOT NULL,
    day            date NOT NULL,
    observed_mm    real NOT NULL,
    forecast_mm    real NOT NULL,
    missing_hours  smallint NOT NULL,
    PRIMARY KEY (run_id, query_cell, day)
);

-- Baseline risk per res-8 cell, hazard and IST day; only yellow (1), orange (2), red (3) are
-- stored, so a missing row is green.
CREATE TABLE IF NOT EXISTS cell_risk (
    run_id    varchar(24) NOT NULL REFERENCES replay_runs ON DELETE CASCADE,
    cell_id   varchar(16) NOT NULL,
    hazard    varchar(16) NOT NULL CHECK (hazard IN ('flood', 'landslide')),
    day       date NOT NULL,
    level     smallint NOT NULL CHECK (level BETWEEN 1 AND 3),
    rain_mm   real,                                    -- the day's rain (flood)
    rain3_mm  real,                                    -- three days to this day (landslide)
    PRIMARY KEY (run_id, cell_id, hazard, day)
);

-- One row per labelled event day, hazard and lead: what the replay issued that many days ahead.
CREATE TABLE IF NOT EXISTS event_replays (
    region_id      varchar(32) NOT NULL,
    event_day      date NOT NULL,
    hazard         varchar(16) NOT NULL,
    lead_days      smallint NOT NULL CHECK (lead_days >= 0),
    run_id         varchar(24) NOT NULL REFERENCES replay_runs ON DELETE CASCADE,
    event_cells    integer NOT NULL,
    max_level      smallint NOT NULL,                  -- highest level on any event cell
    cells_orange   integer NOT NULL,                   -- event cells at orange or red
    pack_orange    integer NOT NULL,                   -- all pack cells at orange or red
    PRIMARY KEY (region_id, event_day, hazard, lead_days, run_id)
);

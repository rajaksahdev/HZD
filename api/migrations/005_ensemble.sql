-- Stage 33: ensemble rain forecasts (ECMWF IFS ENS and NCEP GEFS through Open-Meteo), one row per
-- member, query cell and IMD day (the 24 hours ending 03:00 UTC on `day`). Additive. Run once by
-- api.db.init_db(). Only days whose whole window lies after the run's start are stored, so every
-- value is as issued. Member 0 is the control run.
CREATE TABLE IF NOT EXISTS forecast_member_days (
    model       varchar(32) NOT NULL,
    run_time    timestamptz NOT NULL,
    member      smallint NOT NULL CHECK (member >= 0),
    query_cell  varchar(16) NOT NULL,
    day         date NOT NULL,
    rain_mm     real CHECK (rain_mm >= 0),
    PRIMARY KEY (model, run_time, member, query_cell, day)
);
CREATE INDEX IF NOT EXISTS forecast_member_days_cell_ix ON forecast_member_days (query_cell, day);

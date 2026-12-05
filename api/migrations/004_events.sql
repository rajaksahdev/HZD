-- Stage 28: one table of labelled hazard events for every pack, linked to the cells they touched.
-- Built by `python -m pipelines.events --region <pack>` (which replaces the pack's rows).
-- Additive. Run once by api.db.init_db().

CREATE TABLE IF NOT EXISTS events (
    event_id      varchar(96) PRIMARY KEY,           -- <source>:<id in that source>
    region_id     varchar(32) NOT NULL REFERENCES regions ON DELETE CASCADE,
    hazard        varchar(16) NOT NULL
        CHECK (hazard IN ('flood', 'flash_flood', 'landslide', 'glof', 'avalanche')),
    label         smallint NOT NULL CHECK (label IN (0, 1)),   -- 1 happened, 0 ruled out
    day           date,                              -- local (IST) calendar day; NULL = undated
    time_utc      timestamptz,                       -- when a time of day is known
    geometry      geometry(Point, 4326),             -- NULL for ward-level rows
    ward_id       varchar(8),                        -- Mumbai rows given per ward
    accuracy_m    real CHECK (accuracy_m > 0),
    coarse        boolean NOT NULL DEFAULT false,    -- located only to its query cell (> 5 km)
    source        varchar(24) NOT NULL,
    source_url    text,
    evidence      varchar(24),
    confidence    varchar(8) CHECK (confidence IN ('high', 'medium', 'low')),
    reviewed      boolean NOT NULL DEFAULT false,
    title         text,
    notes         text,
    CHECK (label = 0 OR source_url IS NOT NULL)      -- every event can be checked by a person
);
CREATE INDEX IF NOT EXISTS events_region_day_ix ON events (region_id, day);
CREATE INDEX IF NOT EXISTS events_gix ON events USING gist (geometry);

-- The cells an event touched: res-8 cells within its accuracy circle, or its res-5 query cell
-- when it is coarse, or the res-8 cells of its ward.
CREATE TABLE IF NOT EXISTS event_cells (
    event_id  varchar(96) NOT NULL REFERENCES events ON DELETE CASCADE,
    cell_id   varchar(16) NOT NULL,
    res       smallint NOT NULL CHECK (res IN (5, 8)),
    PRIMARY KEY (event_id, cell_id)
);
CREATE INDEX IF NOT EXISTS event_cells_cell_ix ON event_cells (cell_id);

-- One label per cell, day and hazard: 1 if any event happened there, else 0 if it was ruled
-- out. A cell-day with no row is UNKNOWN, never "no event".
CREATE OR REPLACE VIEW cell_day_labels AS
SELECT e.region_id, ec.cell_id, ec.res, e.day, e.hazard,
       max(e.label) AS label,
       count(*) AS n_events,
       bool_and(e.coarse) AS coarse_only,
       string_agg(DISTINCT e.source, ',') AS sources
FROM events e
JOIN event_cells ec USING (event_id)
WHERE e.day IS NOT NULL
GROUP BY e.region_id, ec.cell_id, ec.res, e.day, e.hazard;

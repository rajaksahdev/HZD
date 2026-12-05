-- Stage 27b: terrain (HAND) and population per cell, and OpenStreetMap features per pack.
-- Additive. Run once by api.db.init_db().

ALTER TABLE cells ADD COLUMN IF NOT EXISTS hand_mean_m real;       -- height above nearest drainage
ALTER TABLE cells ADD COLUMN IF NOT EXISTS hand_min_m real;
ALTER TABLE cells ADD COLUMN IF NOT EXISTS hand_p10_m real;
ALTER TABLE cells ADD COLUMN IF NOT EXISTS population double precision
    CHECK (population >= 0);                                        -- people (WorldPop)
ALTER TABLE cells ADD COLUMN IF NOT EXISTS population_source varchar(48);

CREATE TABLE IF NOT EXISTS osm_roads (
    region_id  varchar(32) NOT NULL REFERENCES regions ON DELETE CASCADE,
    osm_id     bigint NOT NULL,                                     -- way id
    highway    varchar(32) NOT NULL,
    name       text,
    geometry   geometry(LineString, 4326) NOT NULL,
    PRIMARY KEY (region_id, osm_id)
);
CREATE INDEX IF NOT EXISTS osm_roads_gix ON osm_roads USING gist (geometry);

CREATE TABLE IF NOT EXISTS osm_pois (
    region_id  varchar(32) NOT NULL REFERENCES regions ON DELETE CASCADE,
    osm_type   char(1) NOT NULL CHECK (osm_type IN ('n', 'w', 'r')),
    osm_id     bigint NOT NULL,
    category   varchar(16) NOT NULL
        CHECK (category IN ('hospital', 'school', 'community_hall', 'shelter', 'assembly_point')),
    name       text,
    tags       jsonb NOT NULL,
    geometry   geometry(Point, 4326) NOT NULL,                      -- polygons: a point inside
    PRIMARY KEY (region_id, osm_type, osm_id, category)
);
CREATE INDEX IF NOT EXISTS osm_pois_gix ON osm_pois USING gist (geometry);

CREATE TABLE IF NOT EXISTS osm_water (
    region_id  varchar(32) NOT NULL REFERENCES regions ON DELETE CASCADE,
    osm_id     bigint NOT NULL,
    kind       varchar(16) NOT NULL
        CHECK (kind IN ('river', 'stream', 'canal', 'drain', 'coastline')),
    name       text,
    geometry   geometry(LineString, 4326) NOT NULL,
    PRIMARY KEY (region_id, osm_id)
);
CREATE INDEX IF NOT EXISTS osm_water_gix ON osm_water USING gist (geometry);

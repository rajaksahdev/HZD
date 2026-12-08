-- Stage 34: safe places per region pack, and the nearest ones for every res-8 cell. Additive.
-- Run once by api.db.init_db(). Rebuilt per pack by `python -m models.safe_places --pack P`.
-- kind 'fallback': where no safe shelter is within 2 km, the least exposed places that pass the
-- flood and road checks (not safe by the landslide rule; accepted 2026-12-08 for the hills).
-- Not an official list: candidates come from OpenStreetMap (and official lists when supplied),
-- checked against terrain; decision support only.
CREATE TABLE IF NOT EXISTS safe_places (
    region_id        varchar(32) NOT NULL REFERENCES regions (region_id) ON DELETE CASCADE,
    place_id         varchar(40) NOT NULL,            -- osm:w123, official:4
    source           varchar(16) NOT NULL CHECK (source IN ('osm', 'official')),
    category         varchar(16) NOT NULL,
    name             text,
    cell_id          varchar(15),                     -- the res-8 cell the place is in
    hand_m           real,                            -- height above the nearest drainage
    slope_deg        real,
    steep_uphill     boolean,                         -- steep ground above it within 200 m
    uphill_max_deg   real,                            -- steepest higher ground within 200 m
    exposure         real,                            -- landslide exposure; under 1 passes
    road_m           real,                            -- to the nearest OSM road (NULL: > 1 km)
    in_lake_corridor boolean NOT NULL DEFAULT false,  -- below a glacial lake (Stage 32b)
    floor_m2         real,
    capacity         integer,                         -- floor_m2 / 3.5 (Sphere); NULL unknown
    flood_safe       boolean NOT NULL,
    landslide_safe   boolean NOT NULL,
    reachable        boolean NOT NULL,
    safe             boolean NOT NULL,                -- safe from every hazard of the pack
    shelter          boolean NOT NULL,                -- counts as a shelter (hospitals do not)
    reasons          text[] NOT NULL DEFAULT '{}',
    people_nearest   real,                            -- people whose nearest safe shelter it is
    geometry         geometry(Point, 4326) NOT NULL,
    PRIMARY KEY (region_id, place_id)
);
CREATE INDEX IF NOT EXISTS safe_places_geom_ix ON safe_places USING gist (geometry);

CREATE TABLE IF NOT EXISTS cell_safe_places (
    region_id  varchar(32) NOT NULL REFERENCES regions (region_id) ON DELETE CASCADE,
    cell_id    varchar(15) NOT NULL,
    kind       varchar(8) NOT NULL CHECK (kind IN ('shelter', 'hospital', 'fallback')),
    rank       smallint NOT NULL CHECK (rank >= 1),
    place_id   varchar(40) NOT NULL,
    km         real NOT NULL,                         -- straight line from the cell's centre
    PRIMARY KEY (region_id, cell_id, kind, rank)
);

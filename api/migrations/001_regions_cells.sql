-- Stage 26: region packs and the H3 grid (res 7 and 8). Additive: no existing table changes.
-- Run once by api.db.init_db(), which records it in schema_migrations.

CREATE TABLE IF NOT EXISTS regions (
    region_id      varchar(32) PRIMARY KEY,             -- 'mumbai', 'uttarakhand_alaknanda'
    title          varchar(128) NOT NULL,
    bbox           geometry(Polygon, 4326) NOT NULL,
    config_sha256  char(64) NOT NULL,                   -- region.yaml as loaded
    loaded_at      timestamptz NOT NULL
);

-- One row per H3 cell; a res-8 cell points to its res-7 parent.
CREATE TABLE IF NOT EXISTS cells (
    cell_id          varchar(15) PRIMARY KEY,           -- H3 index, hex string
    res              smallint NOT NULL CHECK (res IN (7, 8)),
    parent_id        varchar(15) REFERENCES cells (cell_id),
    geometry         geometry(Polygon, 4326) NOT NULL,
    centroid         geometry(Point, 4326) NOT NULL,
    area_km2         double precision NOT NULL,
    land_share       real,                              -- share of the hexagon inside the pack's area
    state_lgd        smallint,                          -- LGD codes: only where region.yaml gives one
    district_lgd     smallint,
    lgd_verified     boolean NOT NULL DEFAULT false,
    census_state     smallint,                          -- Census 2011 codes (DataMeet)
    census_district  smallint,
    elev_min_m       real,                              -- Copernicus GLO-30 (a surface model)
    elev_mean_m      real,
    elev_max_m       real,
    elev_p10_m       real,
    elev_p90_m       real,
    slope_mean_deg   real,
    dem_source       varchar(32),
    CHECK ((res = 7 AND parent_id IS NULL) OR (res = 8 AND parent_id IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS cells_geometry_gix ON cells USING gist (geometry);
CREATE INDEX IF NOT EXISTS cells_parent ON cells (parent_id);
CREATE INDEX IF NOT EXISTS cells_census_district ON cells (census_district);

CREATE TABLE IF NOT EXISTS region_cells (
    region_id  varchar(32) NOT NULL REFERENCES regions ON DELETE CASCADE,
    cell_id    varchar(15) NOT NULL REFERENCES cells,
    PRIMARY KEY (region_id, cell_id)
);

-- Admin layers of a pack: Mumbai wards, districts.
CREATE TABLE IF NOT EXISTS admin_units (
    region_id  varchar(32) NOT NULL REFERENCES regions ON DELETE CASCADE,
    layer      varchar(16) NOT NULL,                    -- 'ward', 'district'
    unit_id    varchar(16) NOT NULL,                    -- 'F-N'; a district's Census 2011 code
    name       varchar(128) NOT NULL,
    lgd_code   integer,
    geometry   geometry(MultiPolygon, 4326) NOT NULL,
    PRIMARY KEY (region_id, layer, unit_id)
);
CREATE INDEX IF NOT EXISTS admin_units_geometry_gix ON admin_units USING gist (geometry);

-- Cell <-> admin unit, with the share of the cell's area inside the unit.
CREATE TABLE IF NOT EXISTS cell_admin (
    region_id   varchar(32) NOT NULL,
    cell_id     varchar(15) NOT NULL REFERENCES cells ON DELETE CASCADE,
    layer       varchar(16) NOT NULL,
    unit_id     varchar(16) NOT NULL,
    share       double precision NOT NULL CHECK (share > 0 AND share <= 1.000001),
    is_primary  boolean NOT NULL,                       -- the unit with the largest share
    PRIMARY KEY (region_id, cell_id, layer, unit_id),
    FOREIGN KEY (region_id, layer, unit_id)
        REFERENCES admin_units (region_id, layer, unit_id) ON DELETE CASCADE
);
CREATE UNIQUE INDEX IF NOT EXISTS cell_admin_one_primary
    ON cell_admin (region_id, cell_id, layer) WHERE is_primary;
CREATE INDEX IF NOT EXISTS cell_admin_unit ON cell_admin (region_id, layer, unit_id);

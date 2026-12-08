-- Stage 35: hazard-aware walking routes per res-8 cell, signed route packs and their key.
-- Additive. Run once by api.db.init_db(). Built by `python -m models.routing --pack P` and
-- `python -m models.route_pack --pack P`.
--
-- profile: which roads are avoided where any other way exists ('none', 'flood', 'landslide');
-- kind: 'shelter' (nearest safe shelter by walking time), 'hospital' (nearest safe hospital),
-- 'least_exposed' (when no safe shelter is within 60 minutes: the nearest place that passes the
-- flood and road checks but not the landslide rule; never called safe).

-- The public half of each route pack signing key. Never alert_keys: packs and alerts are signed
-- with different keys (decision of 2026-12-01), and their key_ids differ (hzp- / hzd-).
CREATE TABLE IF NOT EXISTS pack_keys (
    key_id     varchar(32) PRIMARY KEY CHECK (left(key_id, 4) = 'hzp-'),
    public_key varchar(64) NOT NULL,              -- raw 32 bytes, base64
    created_at timestamptz NOT NULL,
    retired_at timestamptz
);

CREATE TABLE IF NOT EXISTS cell_routes (
    region_id  varchar(32) NOT NULL REFERENCES regions (region_id) ON DELETE CASCADE,
    cell_id    varchar(15) NOT NULL,
    profile    varchar(12) NOT NULL CHECK (profile IN ('none', 'flood', 'landslide')),
    kind       varchar(16) NOT NULL CHECK (kind IN ('shelter', 'hospital', 'least_exposed')),
    place_id   varchar(40) NOT NULL,
    road_km    real NOT NULL,
    walk_min   real NOT NULL,                     -- Tobler's hiking function on the DEM
    flagged_m  real NOT NULL,                     -- metres on roads the profile avoids (0: none)
    snap_m     real NOT NULL,                     -- cell centre to the first road node
    frag       integer NOT NULL,                  -- its first fragment (route_fragments)
    geometry   geometry(LineString, 4326) NOT NULL,  -- the whole line
    PRIMARY KEY (region_id, cell_id, profile, kind)
);
CREATE INDEX IF NOT EXISTS cell_routes_place_ix ON cell_routes (region_id, place_id);

-- Routes of one search share their ends. A fragment holds a route up to the first node an
-- earlier route already holds, then points into that route's fragment (next_frag, next_pos =
-- vertex index), so packs store every stretch once (models.routing.Tree).
CREATE TABLE IF NOT EXISTS route_fragments (
    region_id  varchar(32) NOT NULL REFERENCES regions (region_id) ON DELETE CASCADE,
    profile    varchar(12) NOT NULL,
    kind       varchar(16) NOT NULL,
    frag       integer NOT NULL,
    next_frag  integer,                           -- NULL: ends at the place
    next_pos   integer,
    geometry   geometry(LineString, 4326) NOT NULL,
    PRIMARY KEY (region_id, profile, kind, frag)
);

CREATE TABLE IF NOT EXISTS route_packs (
    region_id  varchar(32) NOT NULL REFERENCES regions (region_id) ON DELETE CASCADE,
    sequence   integer NOT NULL CHECK (sequence >= 1),
    created_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    key_id     varchar(32) NOT NULL REFERENCES pack_keys (key_id),
    sha256     char(64) NOT NULL,                 -- of the gzip file as served
    bytes      integer NOT NULL,
    cells      integer NOT NULL,
    path       text NOT NULL,                     -- under data/processed/route_packs/
    PRIMARY KEY (region_id, sequence)
);

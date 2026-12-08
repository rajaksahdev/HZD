-- Stage 39: signed offline base maps (models/map_pack.py), one row per built file. Additive.
-- Signed with the route pack key (pack_keys, hzp-), never an alert key.
CREATE TABLE IF NOT EXISTS map_packs (
    region_id  varchar(32) NOT NULL REFERENCES regions (region_id) ON DELETE CASCADE,
    sequence   integer NOT NULL,
    created_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    key_id     varchar(32) NOT NULL CHECK (left(key_id, 4) = 'hzp-'),
    sha256     char(64) NOT NULL,
    bytes      integer NOT NULL,
    roads      integer NOT NULL,                 -- road lines after merging
    points     integer NOT NULL,                 -- road vertices after simplifying
    path       varchar(200) NOT NULL,            -- under settings.processed_dir
    PRIMARY KEY (region_id, sequence)
);

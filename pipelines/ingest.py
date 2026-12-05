"""One command for the region-pack data sources (Stage 27 on).

python -m pipelines.ingest --region mumbai --source all
python -m pipelines.ingest --region uttarakhand_alaknanda --source terrain
python -m pipelines.ingest --check                     cells, HAND, hospitals, schools, people

Sources run in the order below; `all` runs every one. --start/--end are for the dated sources
of Stage 27a; the static sources here (DEM, terrain, OSM, WorldPop) ignore them and say so.
Every download is cached in data/raw/ with its SHA-256 and listed in catalog.yaml.
"""

import argparse
import sys
import time
from datetime import date

from sqlalchemy import text

import regions
from api.db import engine, init_db
from pipelines import catalog, terrain
from pipelines.sources import copdem, osm_geofabrik, worldpop

SOURCES = {  # name -> (function(pack, engine), static: ignores --start/--end)
    "copdem": (copdem.ingest, True),
    "terrain": (terrain.ingest, True),
    "osm": (osm_geofabrik.ingest, True),
    "worldpop": (worldpop.ingest, True),
}

CHECK = text(
    """
    SELECT r.region_id,
           count(*) FILTER (WHERE c.res = 8),
           count(*) FILTER (WHERE c.res = 8 AND c.land_share > 0 AND c.hand_mean_m IS NULL),
           (SELECT count(*) FROM osm_pois p WHERE p.region_id = r.region_id
                AND p.category = 'hospital'),
           (SELECT count(*) FROM osm_pois p WHERE p.region_id = r.region_id
                AND p.category = 'school'),
           round(sum(c.population) FILTER (WHERE c.res = 8))
    FROM regions r
    JOIN region_cells rc ON rc.region_id = r.region_id
    JOIN cells c ON c.cell_id = rc.cell_id
    WHERE r.region_id = ANY(:packs)
    GROUP BY r.region_id ORDER BY r.region_id
    """
)


def check() -> list[tuple]:
    with engine.connect() as conn:
        return conn.execute(CHECK, {"packs": regions.names()}).fetchall()


def print_check() -> None:
    print("pack                    cells  missing HAND  hospitals  schools  population")
    for pack, cells, missing, hospitals, schools, people in check():
        people = f"{people:,.0f}" if people is not None else "-"
        print(f"{pack:22} {cells:6} {missing:13} {hospitals:10} {schools:8}  {people:>11}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--region", choices=regions.names())
    parser.add_argument("--source", choices=[*SOURCES, "all"])
    parser.add_argument("--start", type=date.fromisoformat)
    parser.add_argument("--end", type=date.fromisoformat)
    parser.add_argument("--check", action="store_true", help="print the per-pack check")
    args = parser.parse_args(argv)
    if not args.check and not (args.region and args.source):
        parser.error("give --region and --source, or --check")
    init_db()
    if args.region:
        pack = regions.load(args.region)
        names = list(SOURCES) if args.source == "all" else [args.source]
        for name in names:
            function, static = SOURCES[name]
            if static and (args.start or args.end):
                print(f"{name}: static source, --start/--end ignored")
            started = time.monotonic()
            result = function(pack, engine)
            print(f"{args.region} {name}: {result} ({time.monotonic() - started:.0f} s)",
                  flush=True)  # fmt: skip
        catalog.render_data_log()
    if args.check or args.region:
        print_check()
    return 0


if __name__ == "__main__":
    sys.exit(main())

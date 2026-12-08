"""One command for the region-pack data sources (Stage 27 on).

python -m pipelines.ingest --region mumbai --source all
python -m pipelines.ingest --region uttarakhand_alaknanda --source terrain
python -m pipelines.ingest --region mumbai --source era5 --start 2024-06-01 --end 2024-09-30
python -m pipelines.ingest --region mumbai --source era5 --start 2024-07-01 --end 2024-07-31 --cost
python -m pipelines.ingest --check                     cells, HAND, hospitals, schools, people

Static sources (27b: DEM, terrain, OSM, population) ignore --start/--end and say so; `all`
runs them, with the pack's own population source (`population:` in region.yaml). Dated
sources (27a: era5, imd, single_runs, glofas; 33: imd_rt) need --start and --end and are run
one by one. `ensemble` (33) takes the latest run only and is left out of `all`.
--cost fetches only the first month of an era5 range and prints its call count.
--sample N (single_runs) fetches only N query cells per pack (Stage 33: long runs of days).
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
from pipelines.sources import (
    copdem,
    ensemble,
    era5,
    glofas,
    himag,
    hrsl,
    imd_cells,
    imerg,
    osm_buildings,
    osm_geofabrik,
    single_runs,
    worldpop,
)

# name -> (function, static). Static: f(pack, engine); dated: f(pack, engine, start, end)
SOURCES = {
    "copdem": (copdem.ingest, True),
    "terrain": (terrain.ingest, True),
    "osm": (osm_geofabrik.ingest, True),
    "osm_buildings": (osm_buildings.ingest, True),  # Stage 34: floor area for capacity
    "worldpop": (worldpop.ingest, True),
    "hrsl": (hrsl.ingest, True),
    "himag": (himag.ingest, True),
    "ensemble": (ensemble.ingest, True),  # the latest run, whatever --start/--end say
    "era5": (era5.ingest, False),
    "imd": (imd_cells.ingest, False),
    "imd_rt": (imd_cells.ingest_realtime, False),
    "single_runs": (single_runs.ingest, False),
    "glofas": (glofas.ingest, False),
    "imerg": (imerg.ingest, False),
}
POPULATION = ("worldpop", "hrsl")
OPTIONAL = ("himag",)  # static sources only for packs that list them (glacial lakes)
NOT_IN_ALL = ("ensemble",)  # live feed (Stage 33): daily, python -m pipelines.sources.ensemble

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
    parser.add_argument("--cost", action="store_true", help="era5: first month only, show calls")
    parser.add_argument("--sample", type=int, help="single_runs: only this many query cells")
    parser.add_argument("--check", action="store_true", help="print the per-pack check")
    args = parser.parse_args(argv)
    if not args.check and not (args.region and args.source):
        parser.error("give --region and --source, or --check")
    if args.source and args.source != "all" and not SOURCES[args.source][1]:
        if not (args.start and args.end):
            parser.error(f"{args.source} is dated: give --start and --end")
        if args.end < args.start:
            parser.error("--end is before --start")
    if args.cost and args.source != "era5":
        parser.error("--cost is for --source era5")
    if args.sample is not None and (args.source != "single_runs" or args.sample < 1):
        parser.error("--sample is a positive number for --source single_runs")
    init_db()
    if args.region:
        pack = regions.load(args.region)
        names = [args.source]
        if args.source == "all":
            names = [n for n, (_, static) in SOURCES.items()
                     if static and (n not in POPULATION or n == pack.population)
                     and (n not in OPTIONAL or n in pack.sources)
                     and n not in NOT_IN_ALL]  # fmt: skip
        for name in names:
            function, static = SOURCES[name]
            if static and (args.start or args.end):
                print(f"{name}: static source, --start/--end ignored")
            started = time.monotonic()
            if static:
                result = function(pack, engine)
            elif name == "era5":
                result = function(pack, engine, args.start, args.end, cost_only=args.cost)
            elif name == "single_runs" and args.sample:
                result = function(pack, engine, args.start, args.end, sample=args.sample)
            else:
                result = function(pack, engine, args.start, args.end)
            print(f"{args.region} {name}: {result} ({time.monotonic() - started:.0f} s)",
                  flush=True)  # fmt: skip
        catalog.render_data_log()
    if args.check or args.region:
        print_check()
    return 0


if __name__ == "__main__":
    sys.exit(main())

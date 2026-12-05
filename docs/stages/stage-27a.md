# Stage 27a: weather and river adapters

Date: 2026-12-05 · Status: committed (see `docs/ROADMAP.md`)

Second half of Stage 27 (27b, the static layers, is d428f2c). Decisions recorded before
Stage 26 are in `docs/ROADMAP.md`; the user chose on 2026-12-05 to backfill ERA5 for
June-September 2015-2025 and to switch Mumbai's population to HRSL.

## What changed

- `api/migrations/003_weather.sql`: `cells.query_cell` (res-5 parent); tables
  `weather_hourly`, `rain_daily`, `forecast_runs`, `river_discharge`; view
  `cell_weather_hourly`. Additive.
- `pipelines/series.py`: one upsert for the four tables (re-running replaces rows).
- `pipelines/sources/era5.py`: ERA5 hourly through Open-Meteo, a month per request for all
  query cells, call-count estimate, `--cost`, waits on the hourly limit.
- `pipelines/sources/imd_cells.py`: IMD daily rain per query cell (nearest grid point with
  data), reusing `imd.py` for downloads.
- `pipelines/sources/single_runs.py`: 00 UTC model runs, 3 days ahead; first available dates
  per model checked and recorded.
- `pipelines/sources/glofas.py`: EWDS `cems-glofas-historical`, largest discharge per query
  cell; reports **blocked** without `EWDS_API_KEY` and sends nothing.
- `pipelines/sources/hrsl.py`: HRSL population per cell; `population:` per pack in
  `region.yaml` (Mumbai `hrsl`, Uttarakhand `worldpop`).
- `pipelines/ingest.py`: dated sources need `--start/--end`; `--cost`; `all` runs the static
  sources with the pack's own population source.
- `regions/`: `era5`, `single_runs` sources; `population` setting; `build.query_cells` and
  `build.set_query_cells`.
- `.env.example`: empty `EWDS_API_KEY`.
- Docs: `docs/weather.md`, README section, CLAUDE.md, ROADMAP (row 27 done, GloFAS blocked),
  `docs/terrain.md` and README (population now HRSL for Mumbai), data log ERA5 row.

## How to run

```bash
docker compose up -d db redis
for y in $(seq 2015 2025); do
  python -m pipelines.ingest --region uttarakhand_alaknanda --source era5 --start $y-06-01 --end $y-09-30
done
python -m pipelines.ingest --region uttarakhand_alaknanda --source imd --start 2000-01-01 --end 2025-12-31
python -m pipelines.ingest --region mumbai --source hrsl
```

## Tests

`tests/test_weather_adapters.py`, 31 tests, fixtures in `tests/fixtures/era5/` and
`tests/fixtures/single_runs/` (cut from real answers):
- Offline, network blocked: ERA5 rows in UTC per cell and hour; impossible values dropped and
  counted (only the value, not the row); location count and UTC checked; call weight and
  months; fetch saves once with checksum and no query string in the manifest; an unfinished
  month is "no data" without a request; 429 waits, other failures do not; Single Runs keeps the
  empty run hour, a missing run (HTTP 400) is "no data", asks for the 00Z run; IMD nearest
  point with data, values over 1,200 mm dropped, day filter; GloFAS largest river per cell,
  missing not zero, request cropped N/W/S/E with the right days, no key = blocked with no
  request; population source per pack; bad dated arguments refused.
- Database: upsert twice replaces; every Mumbai cell's query cell is its H3 res-5 parent and the
  view returns the parent's hours; migration 003 once.
- Data checks on the backfill: every loaded ERA5 month has every hour for every query cell;
  every loaded IMD year has every day; Mumbai HRSL population between 11 and 15 M.

Full suite: 386 passed (355 before + 31), none skipped.

## Results

| | Mumbai | Uttarakhand |
|---|---|---|
| Query cells (res 5) | 6 | 57 |
| ERA5 hourly | 543,600 rows (124 months) | 3,041,064 rows (73 months) |
| IMD daily 2000-2025 | 56,982 rows | 541,329 rows |
| Single Runs | 2 runs, 864 rows | - |
| Population | 13,216,501 (HRSL) | 691,720 (WorldPop) |

One ERA5 month for Uttarakhand: about 126 calls, 3 s. No value was dropped by the limits.

## Known limits

- GloFAS blocked on `EWDS_API_KEY`; live download untested.
- Single Runs reach back to 2024-05 (ECMWF) and 2026-05 (others): no forecasts for Sikkim 2023.
- ERA5 rain is smooth at 25 km; IMD is daily.
- ERA5 holds more than planned: a refresh with one long range fetched every month in it
  (all Mumbai months June 2015-September 2025; Uttarakhand also October 2015-February 2019),
  about 4,700 extra calls, stopped by hand. The extra months are complete and kept.
- `catalog.yaml` is rewritten by each ingest; two ingests running at the same time can lose one
  of their catalogue updates. Run them one after another (or re-run one: it downloads nothing
  and records again).

## Next

Stage 28: event labels database.

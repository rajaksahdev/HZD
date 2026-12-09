# Weather and river data per query cell (Stage 27a)

```bash
docker compose up -d db redis
python -m pipelines.ingest --region uttarakhand_alaknanda --source era5 --start 2024-07-01 --end 2024-07-31 --cost
python -m pipelines.ingest --region mumbai --source era5 --start 2024-06-01 --end 2024-09-30
python -m pipelines.ingest --region mumbai --source imd --start 2000-01-01 --end 2025-12-31
python -m pipelines.ingest --region mumbai --source single_runs --start 2024-07-29 --end 2024-07-30
python -m pipelines.ingest --region uttarakhand_alaknanda --source glofas --start 2013-06-01 --end 2013-06-30   # blocked
```

Dated sources need `--start` and `--end`. Each is fetched once per **query cell** (the H3 res-5
parent of the pack's cells: 6 in Mumbai, 57 in Uttarakhand), not per res-7/8 cell. Every
res-7/8 cell knows its query cell (`cells.query_cell`), and the view `cell_weather_hourly` gives
each cell its query cell's hours. Downloads are kept in `data/raw/` with checksums and listed
in `catalog.yaml`; running a range again downloads nothing and rewrites the same rows.

## Tables (migration `003_weather.sql`)

| Table | Key | Values | Source |
|---|---|---|---|
| `weather_hourly` | source, query_cell, time (UTC) | rain mm in the hour ending at `time`, temperature, humidity, wind | `era5` |
| `rain_daily` | source, query_cell, day | rain mm in the day ending 03:00 UTC (08:30 IST) | `imd` |
| `forecast_runs` | model, run_time, query_cell, valid_time | rain, temperature | `single_runs` |
| `river_discharge` | source, query_cell, day | m³/s, largest river in the cell | `glofas` |

## Sources

- **ERA5 hourly** (`pipelines/sources/era5.py`): Open-Meteo archive API, `models=era5`, about
  25 km, no account. A calendar month per request for all query cells. Open-Meteo counts
  locations × max(1, variables/10) × max(1, days/14) calls: one month for Uttarakhand's 57
  cells is about 126 calls (measured with `--cost`: 3 s, no limit hit). A 429 waits 10 minutes
  and tries again, up to 6 times.
- **IMD daily rain** (`pipelines/sources/imd_cells.py`): the 0.25° yearly files through
  `imd.py`; each query cell takes the nearest grid point with data (Mumbai's sea-side cells snap
  to land). Finished years only.
- **Single Runs** (`pipelines/sources/single_runs.py`): the 00 UTC run of `ecmwf_ifs`, 5 days
  ahead (3 until Stage 29a), as forecasters had it that morning. Checked on 2026-12-05 (first of each month from
  2024-01): `ecmwf_ifs` from **2024-05**; `ecmwf_ifs025`, `gfs_global`, `icon_global` only
  from **2026-05**. Wayanad (30 Jul 2024) is covered; Sikkim (4 Oct 2023) is not. Event packs
  come with Stage 29.
- **GloFAS** (`pipelines/sources/glofas.py`): key received 2026-12-09 (`EWDS_API_KEY`,
  `docs/NEEDS_FROM_ME.md` item 1; the GloFAS licence must also be accepted on the dataset page).
  EWDS had renamed the request fields (`hyear/hmonth/hday` -> `year/month/day`, new
  `timespan: time_mean`) and the variable (`dis24` -> `avg_dis`); the adapter now uses the new
  names and still reads old files. Live check on the Alaknanda near Rudraprayag: the 24 h mean
  flow rose from 158 m³/s (14 Jun 2013) to 691 m³/s (18 Jun), far below the real peak because
  GloFAS is driven by ERA5 rain. Without the key it still reports "blocked" and sends nothing.

## Held after this stage

| Source | Mumbai | Uttarakhand |
|---|---|---|
| ERA5 hourly | every month, June 2015 to September 2025 (124 months) | June-September 2015-2025, plus October 2015 to February 2019 (73 months) |
| IMD daily | 2000-2025, every day | 2000-2025, every day (541,329 rows) |
| Single Runs | 29 and 30 Jul 2024 (3 days); 5 days before each of 3 events (Stage 29a) | 5 days before each of 4 events (Stage 29a; 12 runs for Aug 2025) |
| GloFAS | not used (no large river) | blocked |

Event packs (Stage 29b), event windows only:

| Pack | ERA5 hourly | IMD daily | Single Runs |
|---|---|---|---|
| `wayanad` | July-August 2024 (2 months, 80 calls) | 2000-2025 (170,946 rows) | 26-30 Jul 2024 |
| `sikkim` | September-October 2023 (2 months, 187 calls) | 2000-2025 (408,371 rows) | none (archive starts May 2024) |
| `himachal_kullu_mandi` | July 2023, June-July 2025 (3 months, 335 calls) | 2000-2025 (484,347 rows) | 26-30 Jun 2025 |

An event whose window has no ERA5 is skipped by the replay, not guessed at: the three packs
hold rain for their own events only, so their older catalogue rows are listed as skipped in
`docs/replay_cells.md`.

IMD years 2000-2004, 2006 and 2018 were downloaded in this stage; IMD is now complete from 2000.

## Known limits

- ERA5 rain is a model's, smooth over 25 km; short cloudbursts are under-counted. The model
  cards (Stage 30) say so.
- The query cell is about 250 km²; a res-8 cell (0.74 km²) gets its query cell's value, so
  rain does not vary inside a query cell. That is finer than ERA5 (25 km) and IMD (27 km) anyway.
- Single Runs reach back only to 2024-05 (ECMWF); older replays use the Previous Runs archive
  of Stage 7 (from 2024) or stay without forecasts.
- The plan was June-September 2015-2025. A catalogue refresh run with one long range
  (2015-06-01 to 2025-09-30) also fetched every month in between: all of Mumbai and Uttarakhand
  up to February 2019, about 4,700 calls more than planned, before it was stopped. The extra
  months are complete and kept. A range fetches every calendar month in it: loop over the
  seasons instead (see `docs/stages/stage-27a.md`). About 126 calls per Uttarakhand month.

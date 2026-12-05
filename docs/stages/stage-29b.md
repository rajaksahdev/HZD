# Stage 29b: three event packs and their replays

Date: 2026-12-05 · Status: committed (see `docs/ROADMAP.md`)

The user accepted all three recommendations on 2026-12-05: Wayanad district, all of Sikkim and
Kullu + Mandi; ERA5 for the event windows only; the four hand-kept events plus the NASA
catalogue rows that fall in the new areas.

## What changed

- `regions/wayanad/`, `regions/sikkim/`, `regions/himachal_kullu_mandi/`: three packs, built
  with cells, HAND, OSM and population (`docs/regions.md`).
- `labels/hill_events.csv`: 8 rows added (Wayanad 2, Sikkim 2, Kullu + Mandi 4), each checked
  against a source page opened on 2026-12-05 (`docs/events.md`).
- `replay/run.py`: an event whose earliest replay predates the Single Runs archive
  (`FORECAST_FROM`, May 2024) is replayed in `observed_as_forecast` mode at lead 0 only, and
  only when ERA5 holds every hour of its window (`era5_complete`, `event_mode`, `window`);
  the rest are skipped, never guessed at.
- `replay/__main__.py`: the report gains a Mode column, a summary line per pack and notes on
  what the rain inputs missed.
- Tests: the per-pack tests in `test_regions.py`, `test_terrain_osm.py` and
  `test_weather_adapters.py` now run over `regions.names()`, so every new pack is checked by
  the existing data checks too.
- Docs: this note, `docs/regions.md`, `docs/events.md`, `docs/weather.md`,
  `docs/replay_cells.md` (generated), README, CLAUDE.md, ROADMAP (row 29 hash 61426e7).

## How to run

```bash
docker compose up -d db redis
python -m regions.build --region wayanad          # and sikkim, himachal_kullu_mandi
python -m pipelines.ingest --region wayanad --source all
python -m pipelines.ingest --region wayanad --source imd --start 2000-01-01 --end 2025-12-31
python -m pipelines.ingest --region wayanad --source era5 --start 2024-07-01 --end 2024-08-31
python -m pipelines.ingest --region wayanad --source single_runs --start 2024-07-26 --end 2024-07-30
python -m pipelines.events --region wayanad
python -m replay --events --report docs/replay_cells.md
```

One pack at a time: two ingests at once lose catalogue entries (see `docs/stages/stage-27a.md`).

## Tests

`tests/test_event_packs.py`, 27 tests:
- Offline: each pack names a district layer, an OSM zone and its three dated sources, and
  claims no unsourced LGD code; no two packs' boxes overlap; every hand-kept event falls in
  exactly one pack, with an `https` source, a 5-character time or none, and `reviewed: no`;
  the 8 new rows are present; `event_mode` switches at the archive's first day; the window
  covers every lead.
- Database: each pack's res-8 cells are in the expected range with a district and a query cell
  for every one, and none outside its own districts; each hand-kept event links to at least one
  cell; the ERA5 window check says
  yes for a loaded window and no for 2010; every hand-kept event was replayed in its own mode
  at its own leads and none is synthetic; observed replays carry no forecast run; forecast
  replays use a run at least 6 h older than the issue time.

Full suite: 476 passed (434 before + 27 new + 15 from the per-pack tests now running over all
five packs instead of two), none skipped.

## Results (`docs/replay_cells.md`)

| Pack | Event days replayed | Orange+ on the event's cells | Skipped (no ERA5) |
|---|---|---|---|
| mumbai | 8 (3 forecast, 5 observed) | 2 | 14 |
| uttarakhand_alaknanda | 17 (4, 13) | 0 | 43 |
| wayanad | 1 (1, 0) | 0 | 3 |
| sikkim | 2 (0, 2) | 0 | 55 |
| himachal_kullu_mandi | 2 (1, 1) | 0 | 53 |

The two hits are Mumbai 29 Aug 2017 and 5 Aug 2020, both in observed mode, where the whole
pack went orange (738 and 707 cells): a city-wide warning, not a targeted one. Stage 30 scores
that properly.

Why the new packs' events stayed green:
- **Wayanad, 30 Jul 2024:** IMD's gauges had 222 mm for the day ending 08:30 IST; ERA5 had at
  most 57 mm a day and the ECMWF runs 21-49 mm. The rule saw about 88 mm of three-day rain,
  under even the yellow level; with IMD's 289 mm it would have been orange before the slope
  step. The rain inputs missed the event, not the rule.
- **Sikkim, 3-4 Oct 2023:** a lake outburst after a landslide into the lake. There is no rain
  signal to find; Stage 32's upstream countdown is what this needs.
- **Kullu + Mandi:** 9 Jul 2023 reached yellow on the event cells with 416 pack cells orange+;
  30 Jun 2025 stayed green, and the cloudburst rows may belong to 1 July (no clock time).

## Known limits

- The event packs hold ERA5 for their own event windows only, so most of their catalogue rows
  cannot be replayed yet. Each is listed as skipped.
- Sikkim is thin in OpenStreetMap: 20 hospitals and 29 schools for 715,020 people.
- Malayalam and Nepali have no alert templates, so Wayanad is `en` and Sikkim `en, hi`.
- The Sikkim flood went on into West Bengal, which no pack covers.
- The hand-kept rows are all `reviewed: no`; three are coarse (15 km) because the sources give
  no point.
- The landslide levels were fitted in Maharashtra and are used everywhere.

## Next

Stage 30: evaluation harness and model cards, which scores these replays against the baseline.

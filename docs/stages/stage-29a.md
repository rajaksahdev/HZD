# Stage 29a: time machine per cell

Date: 2026-12-05 · Status: committed (see `docs/ROADMAP.md`)

The user accepted both recommendations on 2026-12-05: split Stage 29 (29a the time machine on
the two existing packs; 29b the Wayanad, Sikkim and Himachal packs), and synthetic scenarios
that only scale or shift real rain.

## What changed

- `replay/`: a new package.
  - `db.py`: the separate replay database `hazardlens_replay` (created on first use, its own
    migrations in `replay/migrations/`). Live tables are read in READ ONLY transactions; the
    URL must differ from the live one.
  - `rain.py`: the as-of rule. Observed (ERA5) hours up to the issue time; forecast hours after
    it from the latest `ecmwf_ifs` run issued at least 6 h before. IST days; missing hours are
    counted, never filled.
  - `baseline.py`: the yardstick rule. Floods use IMD daily classes 64.5 / 115.6 / 204.5 mm,
    adjusted by HAND (low ground 5 m, high 20 m). Landslides use the Stage 15 three-day levels
    124 / 222 / 313 mm, adjusted by slope (15° and 25°).
  - `synthetic.py`: scale, shift later in time (never earlier), or shift one query cell towards
    a compass direction.
  - `run.py`: one replay (`replay_runs`, `query_rain`, `cell_risk`) and event replays at leads
    0, 1 and 2 days (`event_replays`, Stage 7 lead-time rule).
  - `__main__.py`: `python -m replay` and the report.
- `api/config.py`, `.env.example`: `REPLAY_DATABASE_URL`, defaulting to the live URL with the
  name `hazardlens_replay`.
- `pipelines/sources/single_runs.py`: runs now 5 days ahead (was 3), so a 2-day lead has three
  days of forecast; files are `<model>_<pack>_00Z_5d.json`. 37 runs (00 UTC, one per day) fetched around the 7 events.
- Docs: `docs/replay_cells.md` (generated), `docs/weather.md`, README section, CLAUDE.md,
  ROADMAP (row 28 hash 42afa18, row 29).

Every replay is TEST (`is_test` cannot be false in the replay database), none creates, approves
or sends an alert, and nothing outside `replay/` reads its tables (a test checks the code).

## How to run

```bash
docker compose up -d db redis
python -m replay --region mumbai --at 2025-08-19T00:00+05:30
python -m replay --region uttarakhand_alaknanda --at 2024-07-31T00:00+05:30 --scale 1.5 --shift-dir E
python -m replay --region mumbai --at 2019-07-02T00:00+05:30 --mode observed_as_forecast
python -m replay --events --report docs/replay_cells.md
```

## Tests

`tests/test_replay_cells.py`, 23 tests:
- Offline: IST day of an hour; the 6-hour run age; observed stops and forecast starts at the
  issue time; missing hours counted; three-day rain; IMD bands; HAND and slope adjustments;
  more rain never lowers a level; scale, time shift (negative refused), spatial shift; stable
  run ids; lead-time rule; bad requests refused before any database use; the replay URL must
  differ from the live one; no code outside `replay/` reads replay results.
- Database: the live connection cannot write; a replay changes no live table and creates no
  `cell_risk` there; the forecast run is at least 6 h older than the issue time and no rain is
  observed after it; replaying twice gives the same rows and keeps the event summaries that cite
  the run; a doubled-rain replay is marked synthetic and TEST and lowers no level; the replay
  database refuses a non-TEST run.
- Data check: all 7 events replayed at every lead with no missing hours.

A bug found by the tests: re-running a replay deleted its run row, and the cascade removed event
summaries citing it. Runs are now updated in place; the check fails with the old code.

Full suite: 434 passed (411 before + 23), none skipped.

## Results (`docs/replay_cells.md`)

| Event | Hazard | On the day | 1 day ahead | 2 days ahead |
|---|---|---|---|---|
| Mumbai 8 Jul 2024 | flood | yellow | green | green |
| Mumbai 26 May 2025 | flood | yellow | green | orange |
| Mumbai 19 Aug 2025 | flood | yellow | green | orange (177 cells) |
| Uttarakhand 31 Jul 2024 | landslide | green | green | green |
| Uttarakhand 22 Aug, 29 Aug, 18 Sep 2025 | flood | green | green | green |

No event reaches orange at lead 0, so the baseline warns none of them by the Stage 7 rule. That
is the yardstick Stage 30 starts from. Two causes are clear:
- ERA5 smooths extremes: about 38 mm over Mumbai on 2 July 2019 (gauges about 375 mm) and
  58 mm on 18 Aug 2025. Once observed rain replaces the forecast, the day total drops. The
  forecast two days ahead had 102 mm for 19 Aug.
- Hill cloudbursts are local and short; a 25 km daily total does not reach 64.5 mm.

## Known limits

- ERA5 as "rain so far" is a stand-in: it is published about 5 days late, so a live system could
  not have used it. Stage 30 should also try IMD and gauges.
- One forecast model (`ecmwf_ifs`, from 2024-05); older events run only as observed-as-forecast,
  which measures no lead time.
- Rain is per query cell (about 250 km²); all res-8 cells in it get the same rain.
- Mumbai labels are per ward, so event cells include high ground the baseline rightly leaves green.
- The landslide levels were fitted in Maharashtra.

## Next

Stage 29b: Wayanad, Sikkim and Himachal event packs, then their replays.

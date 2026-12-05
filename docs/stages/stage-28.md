# Stage 28: event labels database

Date: 2026-12-05 · Status: committed (see `docs/ROADMAP.md`)

The user accepted both recommendations on 2026-12-05: a short hand-kept list of major
Uttarakhand events with opened sources, and coarse events kept but linked only to their res-5
query cell.

## What changed

- `api/migrations/004_events.sql`: `events` (one row per labelled event; the database refuses
  an event without a source link), `event_cells`, view `cell_day_labels`. Additive.
- `pipelines/events.py`: loaders for `flood_csv`, `hill_csv`, `glc`, `reports` (validated,
  never TEST) and `gsi` (blocked until an export is placed); `EventRow` checks; IST to UTC;
  cell linking (ward, 5 km circle, or query cell); `python -m pipelines.events --region|--list`.
- `labels/hill_events.csv`: 8 Chamoli and Rudraprayag events, 2013-2025, each with a source
  page opened on 2026-12-05 and quoted in its notes; `reviewed: no`.
- Docs: `docs/events.md`, README section, CLAUDE.md, ROADMAP (row 27 hash 0c95146, row 28).

## How to run

```bash
docker compose up -d db redis
python -m pipelines.events --region mumbai
python -m pipelines.events --region uttarakhand_alaknanda
python -m pipelines.events --list
```

## Tests

`tests/test_events.py`, 25 tests:
- Offline: a good row passes; 8 kinds of bad row rejected for the right reason (no link, not a
  link, future day, naive time, no place, half a point, unknown hazard, outside the pack); a
  ruled-out day needs no link; IST to UTC; the 5 km coarse rule; the ward table loader with
  stable ids; the committed hill list is clean; GLC accuracy, category, bbox and missing link.
- Database: rebuild twice gives the same events and links; TEST reports never become labels;
  zeros come only from ruled-out rows; an event beats a ruled-out row on the same cell-day; the
  database refuses an event without a source; migration 004 once.
- Data checks: every source loaded with nothing rejected; GSI marked blocked; the hill events
  all land on cells (Kedarnath on at least 5 res-8 cells); every event inside its pack.

Full suite: 411 passed (386 before + 25), none skipped.

## Results

| Pack | Events | Coarse | Outside the area | Cell-days labelled |
|---|---|---|---|---|
| mumbai | 45 floods + 22 ruled out (ward), 29 landslides (GLC) | 3 | 10 GLC | flood 1,115 (1) / 692 (0); landslide 846 |
| uttarakhand_alaknanda | 76 landslides (GLC), 8 hand-kept | 43 | 8 GLC | landslide 2,875; flash flood 251; GLOF 117; avalanche 1 |

## Known limits

- Mumbai flood labels are per ward: every cell of a flooded ward gets a 1.
- GLC ends in 2017; 40 of its 76 Uttarakhand rows are coarse.
- No hard negatives; GSI inventory blocked on a manual export; hill list unreviewed.
- Ukhimath 2012 and Tarsali 2023 left out: their source pages could not be opened.

## Next

Stage 29: time machine replay and synthetic data.

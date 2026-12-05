# Event labels database (Stage 28)

```bash
docker compose up -d db redis
python -m pipelines.events --region mumbai
python -m pipelines.events --region uttarakhand_alaknanda
python -m pipelines.events --list
```

Every labelled hazard event of a pack sits in one table, `events`, linked to the cells it
touched (`event_cells`). The view `cell_day_labels` gives one label per cell, day and hazard. A
rebuild replaces the pack's rows, so running it twice gives the same table. Code:
`pipelines/events.py`; schema: `api/migrations/004_events.sql`.

## Sources

| Source | What | Pack | Rows (2026-12-05) |
|---|---|---|---|
| `flood_csv` | `labels/flood_events.csv`, hand-kept, per ward (Stages 3-5) | Mumbai | 45 floods, 22 ruled out |
| `hill_csv` | `labels/hill_events.csv`, hand-kept major events (this stage) | Uttarakhand | 8 |
| `glc` | NASA Global Landslide Catalog export (Stage 10 download, 2007-2017) | both | Mumbai 29, Uttarakhand 76 |
| `reports` | citizen reports a person validated (Stage 19); **TEST reports never count** | Mumbai | 0 (all 7 so far are TEST) |
| `gsi` | GSI landslide inventory, exported by hand into `data/manual/gsi/` | both | **blocked** (NEEDS_FROM_ME item 2) |

Every event (label 1) has a link a person can open; the database refuses one without. Bad rows
(no link, a future day, outside the pack, a naive time, an unknown hazard) are dropped and
counted in the summary; none were dropped in the current build.

### The hand-kept hill list

`labels/hill_events.csv` holds 8 events from 2013 to 2025 in Chamoli and Rudraprayag:
Chorabari Lake breach above Kedarnath (17 Jun 2013), the Rishiganga flood at Rini (7 Feb 2021),
the Sumna avalanche (23 Apr 2021), the Gaurikund landslide (night of 3 Aug 2023), landslides on
the Kedarnath route (31 Jul 2024), and floods at Tharali (22 Aug 2025), Basukedar (29 Aug 2025)
and Nandanagar (18 Sep 2025). Each row's source page was opened and its date and place checked
against the page on 2026-12-05; the notes quote it. All are `reviewed: no` until someone on the
team checks them. The points are approximate places, not from the sources: rough ones carry a
10 or 25 km accuracy and are therefore coarse. Left out because no source page could be opened:
the Ukhimath cloudburst (13-14 Sep 2012) and the Tarsali landslide (10 Aug 2023).

## Linking to cells

| Event located by | Linked to |
|---|---|
| a ward (Mumbai table, dry days) | every res-8 cell whose primary ward it is |
| a point within 5 km (`accuracy_m` ≤ 5,000) | the pack's res-8 cells within that distance |
| a coarser point | its res-5 query cell only (`coarse`), when that is one of the pack's |

Coarse events are for area-level scoring (Stage 30), never for cell-level training. Events
that touch no cell of the pack (inside the bbox, outside the wards or districts) are kept and
counted as `outside_area`: 10 GLC rows in Mumbai, 8 in Uttarakhand.

## Labels per cell and day

`cell_day_labels`: `label` 1 if any event happened on that cell and day, else 0 if a source
ruled it out (Mumbai's dry days, a validated "no flooding" report). **A cell-day with no row is
unknown.** Heavy rain without a report is not turned into a 0: the Stage 5 flood model
over-warns because it saw only dry-day negatives, and fake negatives would hide that, not fix it.

Current view: Mumbai 1,115 flood cell-days (1) and 692 ruled out (0), 846 landslide cell-days;
Uttarakhand 2,875 landslide, 251 flash-flood, 117 GLOF and 1 avalanche cell-days.

## Known limits

- Mumbai's flood rows are per ward, so every cell of a flooded ward gets a 1, including dry
  high ground. Stage 31 has to weight or thin these, for example by HAND.
- GLC stops in 2017 and is news-based; 40 of 76 Uttarakhand rows are coarse (over 5 km).
- No hard negatives yet (rainy days known not to flood); they need BMC or SDMA records.
- The hill list is short and unreviewed; GSI's inventory (undated polygons) would add many
  landslides for Stage 32 once exported.

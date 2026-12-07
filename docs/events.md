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
| `hill_csv` | `labels/hill_events.csv`, hand-kept major events (Stage 28, more in 29b) | Uttarakhand, and the three event packs | 16: Uttarakhand 8, Wayanad 2, Sikkim 2, Kullu + Mandi 4 |
| `glc` | NASA Global Landslide Catalog export (Stage 10 download, 2007-2017) | every pack | Mumbai 29, Uttarakhand 76, Wayanad 6, Sikkim 77, Kullu + Mandi 73 |
| `reports` | citizen reports a person validated (Stage 19); **TEST reports never count** | Mumbai | 0 (all 7 so far are TEST) |
| `bipad` | BIPAD, Nepal's disaster portal (NDRRMA): verified landslide, flood and glacier lake incidents, 2011 to now (Stage 30b) | Nepal only | Nepal Bagmati: 1,324 landslides, 441 floods (2026-12-07); 369 of 1,765 fall in the bbox but outside the eight districts |

A pack takes the rows of `hill_csv` and `glc` that fall inside it, so one file serves every pack.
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

Stage 29b added 8 rows in the three event packs, each checked against its source page on
2026-12-05 the same way: the Mundakkai landslide and the Chooralmala slide four hours later
(30 Jul 2024, Wayanad); the landslide into South Lhonak Lake at 22:13 IST on 3 Oct 2023 and the
flood reaching the Teesta-III dam at Chungthang about 00:30 on 4 Oct (Sikkim); the Beas flood
at Mandi town and on NH 3 in Kullu (9 Jul 2023) and the Thunag and Gohar cloudbursts (night of
30 Jun 2025, Mandi). Wikipedia's coordinates for the Wayanad landslide (11.78 N, 76.23 E) are
about 30 km north of the villages, so the points come from OSM instead; Thunag has no point in
either source, so the nearest hospital stands in at 15 km accuracy (coarse). The two 2025
cloudburst rows are dated 30 June with no clock time: the reports say "the intervening night
of June 30 and July 1", so the rain may have fallen after midnight.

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

### BIPAD (Stage 30b)

`pipelines/sources/bipad.py` reads the public incident API (no key), the whole country, for
three hazards (landslide 17, flood 11, glacial lake outburst 26), and keeps each list unchanged
in the raw zone. Only incidents marked verified and approved become labels, and only in packs
whose `country` is NPL (Sikkim's bbox reaches into east Nepal and takes none). The link of each
row is the incident's own API page. The point is often the centre of the municipal ward the
incident was reported in, so it is taken as accurate to 1 km; the date is the Nepal day given.
Most incidents are small (a road blocked, a house hit): one big storm gives many rows, e.g.
106 landslides and 22 floods on 28 Sep 2024. The Rasuwagadhi flood of 8 Jul 2025 (a glacier
lake outburst in Tibet) is logged as a flood. Rows are `reviewed: no` and `confidence: medium`.

## Known limits

- Mumbai's flood rows are per ward, so every cell of a flooded ward gets a 1, including dry
  high ground. Stage 31 has to weight or thin these, for example by HAND.
- GLC stops in 2017 and is news-based; 40 of 76 Uttarakhand rows are coarse (over 5 km).
  BIPAD (Nepal, 30b) is the first source with labels after 2017 in numbers; India has none.
- No hard negatives yet (rainy days known not to flood); they need BMC or SDMA records.
- The hill list is short and unreviewed; GSI's inventory (undated polygons) would add many
  landslides for Stage 32 once exported.

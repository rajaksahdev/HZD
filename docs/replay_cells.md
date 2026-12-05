# Time machine: event replays per cell (Stage 29a)

Generated 2026-12-05 by `python -m replay --events --report docs/replay_cells.md`. Every replay is TEST and lives in the replay database.

Each labelled event day (`events`, Stage 28) is replayed as issued at 00:00 IST. Events from May 2024 (**forecast**): on the day and 1 and 2 days before, with the ecmwf_ifs run issued at least 6 h earlier and ERA5 as the rain observed so far. Older events (**observed**): ERA5 as a perfect forecast, on the day only, and only where ERA5 holds every hour; this measures no lead time. The rule is the baseline (`replay/baseline.py`): IMD daily classes (64.5, 115.6, 204.5) mm for floods, adjusted by HAND; three-day rain (124.0, 222.0, 313.0) mm for landslides, adjusted by slope.

Lead time = the largest lead at which the event's cells were orange or red, with every shorter lead also orange or red.

## himachal_kullu_mandi

2 event days replayed (1 forecast, 1 observed); 53 skipped (no ERA5 for the window). Orange+ on the event's cells on the day: 0 of 2; yellow+: 1.

| Event day | Hazard | Mode | Event cells | On the day | 1 day ahead | 2 days ahead | Lead time | Pack cells orange+ on the day |
|---|---|---|---|---|---|---|---|---|
| 2023-07-09 | flood | observed | 368 | yellow (0 orange+) | - | - | not warned | 416 |
| 2025-06-30 | flood | forecast | 686 | green (0 orange+) | green (0 orange+) | green (0 orange+) | not warned | 0 |

## mumbai

8 event days replayed (3 forecast, 5 observed); 14 skipped (no ERA5 for the window). Orange+ on the event's cells on the day: 2 of 8; yellow+: 5.

| Event day | Hazard | Mode | Event cells | On the day | 1 day ahead | 2 days ahead | Lead time | Pack cells orange+ on the day |
|---|---|---|---|---|---|---|---|---|
| 2015-06-12 | landslide | observed | 9 | green (0 orange+) | - | - | not warned | 0 |
| 2017-08-29 | flood | observed | 137 | red (136 orange+) | - | - | orange+ (no lead measured) | 738 |
| 2019-07-02 | flood | observed | 109 | green (0 orange+) | - | - | not warned | 0 |
| 2020-08-05 | flood | observed | 71 | red (71 orange+) | - | - | orange+ (no lead measured) | 707 |
| 2021-07-18 | flood | observed | 149 | green (0 orange+) | - | - | not warned | 0 |
| 2024-07-08 | flood | forecast | 146 | yellow (0 orange+) | green (0 orange+) | green (0 orange+) | not warned | 0 |
| 2025-05-26 | flood | forecast | 37 | yellow (0 orange+) | green (0 orange+) | orange (32 orange+) | not warned | 0 |
| 2025-08-19 | flood | forecast | 237 | yellow (0 orange+) | green (0 orange+) | orange (177 orange+) | not warned | 0 |

## sikkim

2 event days replayed (0 forecast, 2 observed); 55 skipped (no ERA5 for the window). Orange+ on the event's cells on the day: 0 of 2; yellow+: 0.

| Event day | Hazard | Mode | Event cells | On the day | 1 day ahead | 2 days ahead | Lead time | Pack cells orange+ on the day |
|---|---|---|---|---|---|---|---|---|
| 2023-10-03 | flood | observed | 10 | green (0 orange+) | - | - | not warned | 0 |
| 2023-10-04 | flood | observed | 26 | green (0 orange+) | - | - | not warned | 0 |

## uttarakhand_alaknanda

17 event days replayed (4 forecast, 13 observed); 43 skipped (no ERA5 for the window). Orange+ on the event's cells on the day: 0 of 17; yellow+: 0.

| Event day | Hazard | Mode | Event cells | On the day | 1 day ahead | 2 days ahead | Lead time | Pack cells orange+ on the day |
|---|---|---|---|---|---|---|---|---|
| 2015-06-25 | landslide | observed | 123 | green (0 orange+) | - | - | not warned | 0 |
| 2015-07-11 | landslide | observed | 29 | green (0 orange+) | - | - | not warned | 0 |
| 2015-07-26 | landslide | observed | 29 | green (0 orange+) | - | - | not warned | 0 |
| 2015-07-28 | landslide | observed | 122 | green (0 orange+) | - | - | not warned | 0 |
| 2015-08-15 | landslide | observed | 122 | green (0 orange+) | - | - | not warned | 0 |
| 2016-06-29 | landslide | observed | 9 | green (0 orange+) | - | - | not warned | 0 |
| 2016-08-04 | landslide | observed | 122 | green (0 orange+) | - | - | not warned | 0 |
| 2016-09-11 | landslide | observed | 124 | green (0 orange+) | - | - | not warned | 0 |
| 2017-04-06 | landslide | observed | 124 | green (0 orange+) | - | - | not warned | 0 |
| 2017-05-20 | landslide | observed | 466 | green (0 orange+) | - | - | not warned | 0 |
| 2017-06-06 | landslide | observed | 125 | green (0 orange+) | - | - | not warned | 0 |
| 2017-07-07 | landslide | observed | 30 | green (0 orange+) | - | - | not warned | 0 |
| 2023-08-03 | landslide | observed | 123 | green (0 orange+) | - | - | not warned | 0 |
| 2024-07-31 | landslide | forecast | 123 | green (0 orange+) | green (0 orange+) | green (0 orange+) | not warned | 0 |
| 2025-08-22 | flood | forecast | 124 | green (0 orange+) | green (0 orange+) | green (0 orange+) | not warned | 0 |
| 2025-08-29 | flood | forecast | 343 | green (0 orange+) | green (0 orange+) | green (0 orange+) | not warned | 0 |
| 2025-09-18 | flood | forecast | 343 | green (0 orange+) | green (0 orange+) | green (0 orange+) | not warned | 0 |

## wayanad

1 event day replayed (1 forecast, 0 observed); 3 skipped (no ERA5 for the window). Orange+ on the event's cells on the day: 0 of 1; yellow+: 0.

| Event day | Hazard | Mode | Event cells | On the day | 1 day ahead | 2 days ahead | Lead time | Pack cells orange+ on the day |
|---|---|---|---|---|---|---|---|---|
| 2024-07-30 | landslide | forecast | 39 | green (0 orange+) | green (0 orange+) | green (0 orange+) | not warned | 0 |

## Reading this

- Orange+ on the event's cells is a hit; the last column shows how much else was orange+ that day (a wide warning is cheap to hit). Stage 30 scores both properly.
- ERA5 as 'rain so far' is a stand-in: a live system would use gauges and radar.
- Mumbai flood labels are per ward, so 'event cells' include dry high ground.
- ERA5 smooths Mumbai's extremes over 25 km: about 38 mm on 2 July 2019, when gauges had about 375 mm. Observed rain therefore rarely reaches the very heavy class there; the forecast often had more (102 mm for 19 Aug 2025, two days ahead).
- Wayanad, 30 Jul 2024: IMD's gridded gauges had 222 mm for the day ending 08:30 IST on the 30th; ERA5 had at most 57 mm a day and the ECMWF runs 21-49 mm. The three-day rain the rule saw (about 88 mm) is under even the yellow level; IMD's (about 289 mm) would have been orange before the slope step. The rain inputs missed it, not the rule.
- Sikkim, 3-4 Oct 2023: a lake outburst after a landslide into the lake, not a rain event; a rain rule cannot see it (Stage 32 adds upstream lakes).
- Skipped events are older catalogue rows whose window has no ERA5 (ERA5 is held for June-September 2015-2025 in Mumbai and Uttarakhand and for event windows only in the Stage 29b packs).
- Days are IST calendar days. An evening event (Kedarnath route, 31 Jul 2024, 19:30 IST) has much of its rain counted on the next day.

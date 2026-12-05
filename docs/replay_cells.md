# Time machine: event replays per cell (Stage 29a)

Generated 2026-12-05 by `python -m replay --events --report docs/replay_cells.md`. Every replay is TEST and lives in the replay database.

Each labelled event day since May 2024 (`events`, Stage 28) was replayed as issued at 00:00 IST on the day and 1 and 2 days before, with the ecmwf_ifs run issued at least 6 h earlier and ERA5 as the rain observed so far. The rule is the baseline (`replay/baseline.py`): IMD daily classes (64.5, 115.6, 204.5) mm for floods, adjusted by HAND; three-day rain (124.0, 222.0, 313.0) mm for landslides, adjusted by slope.

Lead time = the largest lead at which the event's cells were orange or red, with every shorter lead also orange or red.

## mumbai

| Event day | Hazard | Event cells | On the day | 1 day ahead | 2 days ahead | Lead time | Pack cells orange+ on the day |
|---|---|---|---|---|---|---|---|
| 2024-07-08 | flood | 146 | yellow (0 orange+) | green (0 orange+) | green (0 orange+) | not warned | 0 |
| 2025-05-26 | flood | 37 | yellow (0 orange+) | green (0 orange+) | orange (32 orange+) | not warned | 0 |
| 2025-08-19 | flood | 237 | yellow (0 orange+) | green (0 orange+) | orange (177 orange+) | not warned | 0 |

## uttarakhand_alaknanda

| Event day | Hazard | Event cells | On the day | 1 day ahead | 2 days ahead | Lead time | Pack cells orange+ on the day |
|---|---|---|---|---|---|---|---|
| 2024-07-31 | landslide | 123 | green (0 orange+) | green (0 orange+) | green (0 orange+) | not warned | 0 |
| 2025-08-22 | flood | 124 | green (0 orange+) | green (0 orange+) | green (0 orange+) | not warned | 0 |
| 2025-08-29 | flood | 343 | green (0 orange+) | green (0 orange+) | green (0 orange+) | not warned | 0 |
| 2025-09-18 | flood | 343 | green (0 orange+) | green (0 orange+) | green (0 orange+) | not warned | 0 |

## Reading this

- Orange+ on the event's cells is a hit; the last column shows how much else was orange+ that day (a wide warning is cheap to hit). Stage 30 scores both properly.
- ERA5 as 'rain so far' is a stand-in: a live system would use gauges and radar.
- Mumbai flood labels are per ward, so 'event cells' include dry high ground.
- ERA5 smooths Mumbai's extremes over 25 km: about 38 mm on 2 July 2019, when gauges had about 375 mm. Observed rain therefore rarely reaches the very heavy class there; the forecast often had more (102 mm for 19 Aug 2025, two days ahead).
- Days are IST calendar days. An evening event (Kedarnath route, 31 Jul 2024, 19:30 IST) has much of its rain counted on the next day.

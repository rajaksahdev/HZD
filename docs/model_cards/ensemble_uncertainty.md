# Model card: ensemble uncertainty (Stage 33)

Written by `python -m evaluation.ensemble` (also inside `python -m evaluation --card all`). Not fitted on the test set, not registered: TEST and decision support only.

## What it is

- **Live:** `python -m pipelines.sources.ensemble` stores every member of ECMWF IFS ENS (51) and NCEP GEFS (31) daily; `python -m models.ensemble --live --pack P` gives the chance of heavy rain per query cell and of orange or worse per res-8 cell. Open-Meteo keeps **no past ensemble runs**, so the live part cannot be scored until a monsoon has been collected (from 2026-12-08 on).
- **Past (scored here):** 50 rain scenarios per ECMWF single run, from how wrong such runs were in the 2026 monsoon (error by forecast size and lead, with real days' error patterns kept across cells and leads). Model refits: 50 flood v2 refits, landslide v2 50+ per pack.

## Scenario fit (June-September 2026, after the test set)

| Pack | Query cells | Runs | Pairs | Bins (observed rain) |
|---|---|---|---|---|
| himachal_kullu_mandi | 4 | 121 | 1448 | lead 1: 4, lead 2: 4, lead 3: 4 (imd_rt) |
| mumbai | 6 | 121 | 2172 | lead 1: 6, lead 2: 6, lead 3: 6 (imd_rt) |
| nepal_bagmati | 4 | 121 | 1448 | lead 1: 3, lead 2: 4, lead 3: 3 (era5) |
| sikkim | 4 | 121 | 1448 | lead 1: 5, lead 2: 4, lead 3: 4 (imd_rt) |
| uttarakhand_alaknanda | 4 | 121 | 1448 | lead 1: 4, lead 2: 4, lead 3: 4 (imd_rt) |
| wayanad | 4 | 121 | 1448 | lead 1: 4, lead 2: 4, lead 3: 5 (imd_rt) |

## Rain: heavy and very heavy days, 2024 and 2025 monsoons

Skill is against each pack's 2000-2014 June-September frequency (1 = perfect, 0 = no better than climatology, below 0 = worse). The single run says 0 or 1; the scenarios give a share.

| Packs | Threshold | Lead | Cell-days | Observed | Brier single run | Brier scenarios | Brier climatology | Skill single run | Skill scenarios (90%) |
|---|---|---|---|---|---|---|---|---|---|
| Mumbai | 64.5 mm | 1 | 1464 | 159 | 0.0949 | 0.0662 | 0.0973 | 0.02 | 0.32 (0.19 to 0.42) |
| Mumbai | 64.5 mm | 2 | 1464 | 159 | 0.0977 | 0.0708 | 0.0973 | -0.00 | 0.27 (0.16 to 0.37) |
| Mumbai | 64.5 mm | 3 | 1464 | 159 | 0.0997 | 0.0707 | 0.0973 | -0.02 | 0.27 (0.14 to 0.37) |
| Mumbai | 115.6 mm | 1 | 1464 | 46 | 0.0314 | 0.0255 | 0.0304 | -0.03 | 0.16 (-0.11 to 0.33) |
| Mumbai | 115.6 mm | 2 | 1464 | 46 | 0.0342 | 0.0301 | 0.0304 | -0.12 | 0.01 (-0.19 to 0.13) |
| Mumbai | 115.6 mm | 3 | 1464 | 46 | 0.0383 | 0.0359 | 0.0304 | -0.26 | -0.18 (-0.67 to 0.10) |
| Hill packs | 64.5 mm | 1 | 4872 | 158 | 0.0339 | 0.0285 | 0.0312 | -0.09 | 0.09 (0.01 to 0.15) |
| Hill packs | 64.5 mm | 2 | 4864 | 159 | 0.0339 | 0.0267 | 0.0314 | -0.08 | 0.15 (0.08 to 0.22) |
| Hill packs | 64.5 mm | 3 | 4856 | 159 | 0.0377 | 0.0304 | 0.0315 | -0.20 | 0.04 (-0.02 to 0.09) |
| Hill packs | 115.6 mm | 1 | 4872 | 17 | 0.0053 | 0.0038 | 0.0035 | -0.53 | -0.09 (-0.21 to -0.02) |
| Hill packs | 115.6 mm | 2 | 4864 | 18 | 0.0045 | 0.0040 | 0.0037 | -0.22 | -0.08 (-0.31 to 0.07) |
| Hill packs | 115.6 mm | 3 | 4856 | 18 | 0.0070 | 0.0040 | 0.0037 | -0.89 | -0.08 (-0.18 to -0.02) |

Climatology used (share of June-September days at or above the threshold, sampled cells):

| Pack | 64.5 mm | 115.6 mm |
|---|---|---|
| himachal_kullu_mandi | 0.003 | 0.001 |
| mumbai | 0.086 | 0.029 |
| nepal_bagmati | 0.031 | 0.009 |
| sikkim | 0.055 | 0.012 |
| uttarakhand_alaknanda | 0.006 | 0.001 |
| wayanad | 0.035 | 0.007 |

### Reliability (all packs and leads)

A reliable chance of 30% comes true on about 30% of the days it is given.

| Threshold | Chance given | Cell-days | Mean chance | Observed share |
|---|---|---|---|---|
| 64.5 mm | 0.0-0.1 | 16291 | 0.01 | 0.02 |
| 64.5 mm | 0.1-0.3 | 1892 | 0.16 | 0.12 |
| 64.5 mm | 0.3-0.5 | 520 | 0.38 | 0.40 |
| 64.5 mm | 0.5-0.7 | 163 | 0.57 | 0.54 |
| 64.5 mm | 0.7-0.9 | 81 | 0.79 | 0.72 |
| 64.5 mm | 0.9-1.0 | 37 | 0.97 | 0.73 |
| 115.6 mm | 0.0-0.1 | 18220 | 0.00 | 0.01 |
| 115.6 mm | 0.1-0.3 | 585 | 0.16 | 0.10 |
| 115.6 mm | 0.3-0.5 | 125 | 0.36 | 0.18 |
| 115.6 mm | 0.5-0.7 | 32 | 0.59 | 0.38 |
| 115.6 mm | 0.7-0.9 | 11 | 0.77 | 0.45 |
| 115.6 mm | 0.9-1.0 | 11 | 0.98 | 0.00 |

### Rain amount

| Pack | Lead | Cell-days | Mean rain observed (mm) | Mean forecast (mm) | Error of the single run (mm) | CRPS of the scenarios (mm) |
|---|---|---|---|---|---|---|
| himachal_kullu_mandi | 1 | 976 | 9.0 | 6.4 | 7.5 | 5.6 |
| himachal_kullu_mandi | 2 | 976 | 9.0 | 6.4 | 7.6 | 5.8 |
| himachal_kullu_mandi | 3 | 976 | 9.0 | 7.0 | 8.0 | 5.9 |
| mumbai | 1 | 1464 | 24.2 | 18.0 | 14.8 | 11.2 |
| mumbai | 2 | 1464 | 24.2 | 16.7 | 15.2 | 11.6 |
| mumbai | 3 | 1464 | 24.2 | 17.0 | 16.1 | 12.3 |
| nepal_bagmati | 1 | 968 | 18.8 | 11.6 | 11.9 | 7.6 |
| nepal_bagmati | 2 | 960 | 18.9 | 11.9 | 11.9 | 7.5 |
| nepal_bagmati | 3 | 952 | 19.0 | 11.6 | 12.5 | 7.9 |
| sikkim | 1 | 976 | 21.1 | 16.9 | 15.3 | 10.3 |
| sikkim | 2 | 976 | 21.2 | 16.5 | 16.3 | 10.4 |
| sikkim | 3 | 976 | 21.3 | 17.2 | 16.9 | 10.8 |
| uttarakhand_alaknanda | 1 | 976 | 12.1 | 11.2 | 9.5 | 6.5 |
| uttarakhand_alaknanda | 2 | 976 | 12.1 | 10.8 | 9.5 | 6.6 |
| uttarakhand_alaknanda | 3 | 976 | 12.1 | 11.1 | 9.9 | 6.9 |
| wayanad | 1 | 976 | 17.0 | 15.0 | 10.9 | 8.4 |
| wayanad | 2 | 976 | 16.8 | 13.2 | 11.1 | 8.4 |
| wayanad | 3 | 976 | 16.7 | 13.9 | 11.7 | 8.8 |

## Levels on labelled event days (sampled cells only)

Event day D, lead L: the run of day D+1-L. `Orange from` counts event days at orange or worse on any event cell; `Mean chance` is the chance of orange or worse on the event's most-warned cell. The last column is the price: how often the pack's sampled cells would carry orange.

| Pack | Lead | Event days | Orange from observed rain | Orange from single run | Mean chance, scenarios (days >= 50%) | Mean chance, scenarios + refits (days >= 50%) | Season days with any orange: single run / chance >= 50% |
|---|---|---|---|---|---|---|---|
| himachal_kullu_mandi | 1 | 0 | — | — | — | — | 82% / 82% of 244 |
| himachal_kullu_mandi | 2 | 0 | — | — | — | — | 82% / 85% of 242 |
| himachal_kullu_mandi | 3 | 0 | — | — | — | — | 82% / 88% of 240 |
| mumbai | 1 | 2 | 2 of 2 | 1 of 2 | 0.66 (1) | 0.64 (1) | 6% / 7% of 244 |
| mumbai | 2 | 2 | 2 of 2 | 2 of 2 | 0.53 (2) | 0.53 (2) | 4% / 6% of 242 |
| mumbai | 3 | 2 | 2 of 2 | 0 of 2 | 0.31 (0) | 0.28 (0) | 2% / 6% of 240 |
| nepal_bagmati | 1 | 60 | 32 of 60 | 28 of 60 | 0.51 (30) | 0.47 (29) | 70% / 75% of 238 |
| nepal_bagmati | 2 | 60 | 32 of 60 | 26 of 60 | 0.46 (28) | 0.44 (27) | 64% / 76% of 236 |
| nepal_bagmati | 3 | 60 | 32 of 60 | 20 of 60 | 0.43 (30) | 0.40 (28) | 59% / 77% of 234 |
| sikkim | 1 | 0 | — | — | — | — | 89% / 92% of 244 |
| sikkim | 2 | 0 | — | — | — | — | 90% / 93% of 242 |
| sikkim | 3 | 0 | — | — | — | — | 91% / 97% of 240 |
| uttarakhand_alaknanda | 1 | 1 | 1 of 1 | 1 of 1 | 1.00 (1) | 1.00 (1) | 87% / 88% of 244 |
| uttarakhand_alaknanda | 2 | 1 | 1 of 1 | 1 of 1 | 1.00 (1) | 1.00 (1) | 92% / 94% of 242 |
| uttarakhand_alaknanda | 3 | 1 | 1 of 1 | 1 of 1 | 1.00 (1) | 1.00 (1) | 93% / 99% of 240 |
| wayanad | 1 | 1 | 1 of 1 | 1 of 1 | 1.00 (1) | 1.00 (1) | 66% / 64% of 244 |
| wayanad | 2 | 1 | 1 of 1 | 1 of 1 | 1.00 (1) | 1.00 (1) | 67% / 62% of 242 |
| wayanad | 3 | 1 | 1 of 1 | 1 of 1 | 1.00 (1) | 1.00 (1) | 66% / 64% of 240 |

## Known limits

- Scenarios, not a real ensemble: they spread one run by its 2026 errors and cannot know when the weather itself is uncertain. The live ensemble can, once a season is collected.
- One season of errors (2026) and the truth for it is IMD's real-time grid (preliminary, fewer gauges) in India and ERA5 in Nepal; 2024-2025 are scored against IMD's finished grid.
- Sampled cells only (6 in Mumbai, 4 per hill pack: Open-Meteo counts every location as a call). Hill packs have few heavy-rain days at 0.25 degree, so their rows are thin.
- Live members are raw, not corrected against IMD: ERA5-like models under-count Mumbai's extremes (Stage 29a).
- Nepal reads ERA5 in 03 UTC days here, the harness in IST days.

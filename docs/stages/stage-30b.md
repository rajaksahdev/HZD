# Stage 30b: Nepal pack, BIPAD landslide labels, NASA IMERG adapter

Date: 2026-12-07 · Status: committed · IMERG **blocked** (Earthdata login)

Asked for on 2026-12-07 ("can u fetch data from nasa earth data and cover nepal side recent
landsliding"); the user accepted the recommendation to do it as a stage before Stage 31
("start ur recommednation"). Plan as recommended: IMERG adapter, a Nepal pack, recent Nepal
landslide labels.

## What changed

- **Packs outside India** (`regions/__init__.py`): a pack has a `country` (IND default, NPL);
  districts can come from geoBoundaries (`source: geoboundaries`, named by `boundary_name`);
  the Geofabrik zone can be `nepal`; `imerg` is a source.
- `regions/boundaries.py`: geoBoundaries gbOpen ADM2 loader, snapshot URL pinned (Nepal: the
  75 districts of 2006, Public Domain). `regions/build.py` uses it and skips the Census update
  for districts without Census codes.
- `regions/nepal_bagmati/region.yaml`: Rasuwa, Sindhupalchok, Nuwakot, Dhading, Kathmandu,
  Lalitpur, Bhaktapur, Kavrepalanchok. Built: 12,913 res-8 cells, 55 query cells, HAND on 99.1%
  of cells, 135,000 road segments, 395 hospitals, 6,239 schools, 4.28 million people.
- `pipelines/sources/worldpop.py` picks the national file by country; `osm_geofabrik.py` knows
  the Nepal extract; `imd_cells.py` **refuses a pack outside India** (it would have taken the
  nearest Indian grid point).
- `pipelines/sources/bipad.py` + loader `bipad` in `pipelines/events.py`: the BIPAD incident
  API (NDRRMA), landslide, flood and glacier lake incidents for all of Nepal since 2011, raw
  JSON kept with checksums; verified and approved incidents inside a Nepal pack's bbox become
  labels (1 km accuracy, link per incident). India packs never take them.
- `pipelines/sources/imerg.py`: NASA GPM IMERG V07 daily (Final, Late fills the rest) through
  `earthaccess`; keeps only the bbox cut in the raw zone; rain_daily source `imerg` /
  `imerg_late`, **UTC days**. Returns `blocked` without a login. Registered in
  `pipelines/ingest.py`; `EARTHDATA_TOKEN` added to `.env.example`.
- ERA5 for Nepal: every June-September 2015-2025 (44 months, 55 query cells).
- Evaluation: methods without input are skipped (no IMD in Nepal; slope only follows ERA5's
  days there); the test set was **refrozen on purpose** with its reason logged; Nepal is a
  holdout fold; the ERA5-vs-IMD sentence compares only packs that have both; four Nepal
  famous days; the rule's registered file carries the test set fingerprint, so the new scores
  are `baseline_rule v2` (v1 keeps the Stage 30 numbers).
- Area page: Nepal in the area list (names in en/hi/mr); its footer names DHM and NDRRMA and
  Nepal's emergency numbers instead of India's. `api/regions_view.py` returns `country`.
  Nepal stays out of `LIVE`.

## How to run

```bash
python -m regions.build --region nepal_bagmati
python -m pipelines.ingest --region nepal_bagmati --source all
python -m pipelines.ingest --region nepal_bagmati --source era5 --start 2024-06-01 --end 2024-09-30
python -m pipelines.events --region nepal_bagmati
python -m evaluation --card all --register
# once EARTHDATA_TOKEN is in .env:
python -m pipelines.ingest --region nepal_bagmati --source imerg --start 2024-09-20 --end 2024-09-30
```

## Tests

`tests/test_nepal.py`, 17 tests: the pack (research only, no IMD, eight districts, India packs
stay IND), district naming per source, geoBoundaries matching and short ids, Nepal URLs for
OSM and WorldPop, IMD refusing Nepal, BIPAD rows (unverified, unapproved, pointless and
outside-bbox incidents dropped; dates as given; links), BIPAD never labelling an India pack
(Sikkim's bbox reaches into Nepal), BIPAD paging and saving once, IMERG blocked without a
login, IMERG cut and nearest-pixel sampling with bad values dropped, the Late Run only filling
days the Final Run lacks; database: the pack covers 8 districts and about 9,160 km2, BIPAD
labels after 2017, every incident inside the districts linked to cells, none in India packs.
`tests/test_evaluation.py`: Nepal added to the holdout folds. The per-pack data checks
(`test_regions`, `test_terrain_osm`, `test_weather_adapters`) now also run on Nepal; the IMD one
skips there (no IMD by design).

Full suite: 545 passed, 2 skipped (both by design: no IMD and no replays for Nepal) in 1 min 34 s; ruff clean.

## Results

Labels (BIPAD, in the pack): 1,324 landslides and 441 floods, 2011-2026, 230 landslides in 2024
alone; 369 more fall inside the bbox but outside the districts and touch no cell. Test period
(2015-2025): 476 landslide days and 165 flood days in Nepal, against 79 disaster days in the
five India packs together.

On Nepal's test days (ERA5 rain; no IMD):

| Hazard | Method | Hits | POD [90%] | Season warn rate |
|---|---|---|---|---|
| Landslide | Stage 29 rule, ERA5 | 15 of 337 | 4% [3-6%] | 5.8% |
| Landslide | Slope only | 304 of 337 | 90% [87-93%] | 100% |
| Flood | Stage 29 rule, ERA5 | 8 of 123 | 7% [3-11%] | 4.3% |

- **28 Sep 2024** is caught: the ERA5 rule is red on the landslide cells and orange on the
  Kathmandu flood cells (with 48% and 7% of the pack at orange).
- **Melamchi (15 Jun 2021)** and **Rasuwagadhi (8 Jul 2025)** stay green: both floods came
  from upstream (debris and glacier water), not from rain on the cells, as with Kedarnath and
  South Lhonak. Stage 32's upstream countdown is for these.
- The Stage 30 finding holds in Nepal too: rain levels fitted on Maharashtra landslides miss
  most Himalayan landslides, and slope alone catches them only by warning every day.

## Known limits

- IMERG is not loaded: no Earthdata login yet (NEEDS_FROM_ME item 14). Until then Nepal's rain
  is ERA5 only, which under-counts extreme days (Stage 30).
- BIPAD incidents are many and small, often placed at the ward's centre, unreviewed; its
  terms of use are not stated on the API (data_log: confirm). Nepal now dominates the pooled
  test numbers; read the per-pack rows.
- No replays for Nepal yet (900+ event days would take hours of Open-Meteo calls); the area
  page lists its days as not replayed. The evaluation scores them directly.
- District polygons are the 2006 set (75 districts); none of the 2015 changes touch the pack.
- Days are IST days in every pack; Nepal is 15 minutes ahead, BIPAD dates are kept as given.
- MLflow holds the cards as first written for v2; the famous-days rows and the verdict wording
  were added after with the same numbers.

## Next

Stage 31: flood model v2 for Mumbai (unchanged plan). Stage 32 now has Nepal's 476 landslide
days to learn per-region rain levels from, with Nepal as a holdout fold.

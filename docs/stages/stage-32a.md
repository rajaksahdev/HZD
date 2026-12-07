# Stage 32a: Landslide model v2 for the hill packs

Date: 2026-12-07 · Status: committed · GSI susceptibility zonation **blocked** (slope step used)

Plan accepted on 2026-12-07 ("oki and next"; recommended options taken): fill in Nepal's ERA5
for 2011–2014 (option 1a), and split Stage 32 into 32a (landslides, this stage) and 32b
(upstream countdown).

## What changed

- **Nepal ERA5 for June–September 2011–2014** (16 months, 55 query cells, every day complete,
  logged in `catalog.yaml`). BIPAD's 2011–2014 landslides can now train.
- `models/monotone.py`: the Stage 31 logistic regression with coefficients kept at zero or
  above, made general. `flood_v2` is unchanged.
- `models/landslide_v2.py`. It reads the database with plain read-only SQL and never imports
  the evaluation harness.
  - **Normals per query cell** come from June–September 2000–2014 of the pack's own rain
    source: IMD in India, ERA5 in Nepal (2011–2014). They are the 95th and 99th percentile of
    three-day rain and the mean fifteen-day rain.
  - **Inputs:** log(1 + three-day rain / 99th percentile) and log(1 + fifteen-day rain / mean).
  - **Labels:** landslide events per query cell and day, June–September 2007–2014. Cell-days
    next to a landslide day are left out.
  - **Models:** one per left-out pack (the frozen `holdout_folds`), plus a final model on all
    six packs.
  - **Levels:** cut at 95/80/40% of training landslide cell-days, from probabilities that are
    themselves out of pack.
- **Evaluation:**
  - `landslide_v2` scores each pack with the model fitted without that pack.
  - `local_p99` is the untrained yardstick: three-day rain against the cell's own
    95th / 99th / 1.5 × 99th percentile.
  - Both run on IMD in India and ERA5 in Nepal, with the Stage 29 slope step.
  - New generated card `docs/model_cards/landslide_v2.md`, registered as `landslide_v2` v1
    with the test-set fingerprint. The landslide rule card gains the two methods.

## How to run

```bash
docker compose up -d db
python -m pipelines.ingest --region nepal_bagmati --source era5 --start 2011-06-01 --end 2011-09-30   # and 2012-2014
python -m models.landslide_v2 --train
python -m models.landslide_v2 --show
python -m evaluation --card all --register
```

## Tests

`tests/test_landslide_v2.py` has 14 tests:
- **Rain windows:** IMD and ERA5 three-day and fifteen-day windows match the harness, and a
  missing day gives no window.
- **Normals:** they ignore test-period rain.
- **Fit:** the monotone fit keeps coefficients at zero or above, and more rain against the
  normal never lowers the chance.
- **Holdout:** an out-of-pack fit never sees the pack it predicts.
- **Levels and labels:** levels are ordered and orange catches 80% out of pack, and days next
  to a landslide day are dropped.
- **Yardstick:** the local rule cuts at the cell's own percentiles.
- **Harness:** it scores a pack with the model that did not see it and applies the slope step.
- **Saved model:** `REGIONS` are the frozen holdout folds and training stops before the test
  set; every saved fold leaves its pack out; the saved model was fitted before the test set,
  with non-negative coefficients and the right rain source per pack.

Full suite: 576 passed, 2 skipped (by design, Nepal) in 1 min 32 s. Ruff check is clean. Format
is clean except `tests/test_evaluation.py`, the known hook-versus-venv ruff mismatch (Stage 31).

## Results

**Training:** 317 landslide cell-days across six packs. Nepal has 110 of them, Wayanad 1.

**Dev years, out of pack:** orange catches 80% of landslide cell-days but is reached on 65% of
cell-days. Red catches 40% on 18%. This was visible before any test score.

**Test, each pack scored by the model that never saw it** (`docs/model_cards/landslide_v2.md`):

| Pack | Rule (IMD; Nepal ERA5) | Slope only | Own 99th percentile | **v2** | v2 season warn rate |
|---|---|---|---|---|---|
| Kullu + Mandi | 0 of 17 | 17 | 1 | **12** | 86% |
| Uttarakhand | 0 of 17 | 17 | 1 | **16** | 92% |
| Sikkim | 0 of 11 | 10 | 0 | **9** | 99% |
| Wayanad | 1 of 2 | 2 | 0 | **2** | 84% |
| Nepal Bagmati | 15 of 337 | 304 | 19 | **252** of 327 | 95% |

**Verdict: the Stage 32a targets are not met.**
- **Catches:** 291 hill test landslide days, against the rule's 16.
- **Warning days:** it warns on 84–99% of season days, close to slope-only (100%).
- **Ranking:** it ranks landslide days better than the rule in only 2 of 5 hill packs.
- **The yardstick says the same:** measuring rain against each cell's own normal behaves like
  the old rule (21 catches pooled, 9–13% warn rate).
- **What this means:** daily rain at 25 km does not tell these catalogued landslide days apart.
  The model was kept as fitted, not retuned after the test scores.

## Known limits

- **Coarse rain:** IMD at 25 km and ERA5 at 0.25° per query cell of about 250 km². The local
  bursts that trigger landslides are mostly invisible to both. ERA5 under-counts extremes, and
  IMERG for Nepal is blocked (item 14).
- **Labels:** catalogues with coarse places and dates (NASA GLC to 2017, BIPAD, hand-kept rows).
  A day without a catalogued landslide counts as none.
- **Slope step:** the Stage 29 one, because the GSI susceptibility zonation is blocked (item 3).
- **Nepal's normals:** four monsoons only (2011–2014).
- **Short fifteen-day windows:** in Nepal the first 14 days of June have no fifteen-day window,
  because ERA5 is held for June–September only.

## Next

- **Stage 32b:** the upstream countdown, for floods that come from upstream (glacier lakes,
  river travel time). Plan first, including which glacier-lake inventory to use.
- **For landslides, the open levers are better inputs, not a cleverer model:**
  - GSI susceptibility zonation (item 3);
  - IMERG at 10 km (item 14);
  - sub-daily rain intensity;
  - reviewed labels.

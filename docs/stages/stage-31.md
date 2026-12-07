# Stage 31: Mumbai flood model v2

Date: 2026-12-07 · Status: committed

Plan approved on 2026-12-07 with option A ("oki with A"): search the news around the very heavy
rain days of 2000-2014 for flood reports, then fit a small model on those years only and score
it once on the frozen Stage 30 test set.

## What changed

- **Labels (training years only).**
  - `labels/mumbai_flood_search.csv` (new) logs one row per day searched: `yes`, `none` or
    `unclear`, the link, and the places named.
  - `labels/flood_events.csv` gains 33 ward rows. They cover the 5 found days that name places,
    each place pinned to a point and given its ward from the ward polygons.
  - All rows are before 2015, so the test-set fingerprint is unchanged (checked).
- **`models/flood_v2.py`** (new). It reads the database with plain read-only SQL and never
  imports the evaluation harness.
  - **Day part:** a logistic regression with coefficients kept at zero or above, on
    log(1 + IMD rain of the day), log(1 + IMD rain of the two days before) and the day's high
    tide. It is fitted on the whole city (the highest value over the six query cells) and
    applied per query cell.
  - **Levels:** cut from out-of-year probabilities. Yellow, orange and red are set where they
    catch 95%, 80% and 40% of the 2005–2014 flood days.
  - **Cell part:** HAND steps, chosen as the tightest pair that catches the 2005–2014 ward
    events as often as the rule's 5 m / 20 m.
  - `cell_levels` gives levels for one day's probabilities, ready for replays.
- **Evaluation:**
  - Method `flood_v2` is added to `evaluation/methods.py` and `run.py`, so it also appears in
    the rule's flood card.
  - New generated card `docs/model_cards/flood_v2.md`, with its verdict against the Stage 30
    targets.
  - `python -m evaluation --card all --register` registers `flood_v2` in MLflow with its
    Mumbai test scores and the test-set fingerprint.
  - `models/registry.py` lists `flood_v2`.

## How to run

```bash
docker compose up -d db
python -m models.flood_v2 --train            # writes data/processed/models/flood_v2.json
python -m models.flood_v2 --show
python -m evaluation --card all --register   # cards, scoreboard, MLflow
```

## Tests

`tests/test_flood_v2.py` has 17 tests:
- **Features:** they read the IMD days exactly as the harness does, and a missing day gives no
  feature.
- **Model:** coefficients never go below zero (shown on data that pull the tide below zero);
  more rain or tide never lowers the chance; out-of-year fits never see the year they predict.
- **Levels:** they are ordered and catch their share; missing input stays missing.
- **Cells:** the HAND steps work as intended, and low cells are warned while high cells never
  are.
- **Labels:** day statuses are flood, next to a flood, unsearched or no report. The search log
  is valid and all before 2015, and the new flood rows are training-year rows that pass the
  label checks.
- **Harness method:** it cuts and steps exactly like the model.
- **Fitted model:** training stops before the frozen test set (`DEV_END`), the saved model was
  fitted on 2005–2014, a dry calm day gives no warning, and 26 July 2005 is red.

Full suite: 562 passed, 2 skipped (both by design: no IMD and no replays for Nepal) in 1 min 29 s.
`ruff check` is clean. `ruff format --check` flags only `tests/test_evaluation.py`, which the
pre-commit hook (ruff 0.6.9) reformatted at the 30b commit; the venv's ruff is 0.17.5 (see
Known limits).

## Results

**Training (June–September 2005–2014).**
- 1,166 days, 26 with a reported flood. Left out: 40 days next to a flood day and 14 unsearched
  very heavy days.
- Coefficients on standardised inputs: rain 2.31, prior rain 1.46, tide 0.12.
- Out of year, orange catches 81% of flood days and is reached on 6.7% of days.
- HAND steps: only cells at or under 1 m are warned. That catches 69% of 39 place reports, the
  same as the rule's steps, with 58% of the city warned against 87%.

**Test, Mumbai's 7 flood days 2015–2025** (`docs/model_cards/flood_v2.md`):

| Method | Caught | Warned share on hits | Season warn rate | PR-AUC |
|---|---|---|---|---|
| Stage 29 rule, IMD | 6 | 63% | 7.3% | 0.20 |
| Heavy-rain rule | 7 | 100% | 26.6% | 0.20 |
| Flood v1 (ward) | 7 | 100% | 62.4% | 0.01 |
| **Flood v2 (cell)** | **7** | **58%** | **10.4%** | **0.39** |

- **All three Stage 30 targets are met:**
  - as many catches as the rule or more;
  - a smaller warned share;
  - half or fewer of v1's warning days.
- **v2 catches 2 Jul 2019**, which the rule misses.
- **Cost:** it warns on about 3 more season days in 100 than the rule.
- **The HAND cut has a price.** Counting every cell of a flooded ward, 55% of flooded cell-days
  are at orange, against the rule's 66%. The smaller warned share comes entirely from this cut,
  and ward-level labels cannot show that it puts the warning on the right cells.

## Known limits

- **Search coverage:**
  - 43 of the 60 very-heavy-rain episodes were searched.
  - The search tool cannot reach several Indian news sites, and almost nothing from 2000–2004
    is online, so those years are left out of training.
  - Dates come from search summaries; no page was opened and nothing has been reviewed.
- **No report is not the same as no flood:** the model gives the chance of a *reported* flood.
- **Seven test days:** one catch more or less moves POD by 14 points.
- **HAND cut at the grid's lower edge:** the chosen cut (1 m for both steps) is the smallest
  value on the grid. That is a sign the ward-level labels cannot tell cells apart, not a
  measured result.
- **Rain and tide inputs:** IMD whole-day rain is used as if known in the morning, which is an
  upper bound with no lead time. The tide is astronomical, with no surge.
- **Not wired into replays.** `replay_runs` does not record which model produced a run, and
  event replays feed the harness's lead-time table. Mixing models there needs a schema change,
  so it was left out of this stage. `flood_v2.cell_levels` is ready for it.
- **`flood_v2` has two registry versions.** v1 was written before the model stopped importing
  the harness. It is the same fit with the same scores; v2 is current.
- **`docs/flood_model.md` is v1's generated report**, so v2's write-up is its card.
- **Ruff versions differ:** the pre-commit hook (`.pre-commit-config.yaml`, ruff v0.6.9) and
  the venv's ruff 0.17.5 format a few lines differently. Bumping the hook's `rev` would end the
  back-and-forth.

## Next

- **Stage 32:** a hill model for landslides and an upstream countdown. Use Nepal's 476
  landslide test days and per-region rain levels, with Nepal as a holdout fold.
- **Promotion and replays:** promoting v2 into the live engine (Stage 20 rule, password +
  TOTP) and wiring it into replays are left for when cell-keyed alerts arrive (Stage 38).

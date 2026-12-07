# Stage 30: evaluation harness and model cards

Date: 2026-12-07 · Status: committed (see `docs/ROADMAP.md`)

The user accepted the three recommendations on 2026-12-07: IMD day D+1 as day D's rain (a
perfect-forecast upper bound, said in every card); one test split for both hazards, 2015-2025;
full cards for the Stage 29 rule, index lines for the seven older models.

## What changed

- `evaluation/` (new package, read only):
  - `testset.yaml` + `testset.py`: dev 2000-2014, **test 2015-2025**, season June-September,
    region-holdout folds for Stages 31-32, and the sha256 fingerprint of the 79 labelled test
    event days (15 flood, 64 landslide). **Frozen before any scoring code existed.**
    `--freeze` refuses to change it again without `--reason`, which is logged in the file.
  - `data.py`: cells, events and their cells, ruled-out cell-days, IMD and ERA5 rain per
    query cell, stored replays. Live reads go through `replay.db.read_live()` (READ ONLY).
  - `methods.py`: every method as "band per unit and day, minus a step per cell": the Stage 29
    rule on IMD or ERA5, the heavy-rain rule (64.5 mm, Stage 5), slope only, and the Mumbai
    ward models v1 (flood XGBoost, landslide risk) on IMD at each ward's query cell.
  - `scores.py`: event-day hits with the warned share of the pack, season warn rate and
    confirmed share, POD/FAR/CSI on Mumbai's labelled cell-days, PR-AUC with base rate,
    lead time from the stored forecast replays; 90% intervals from resampling whole days.
  - `run.py`, `card.py`, `__main__.py`: `python -m evaluation --card all --register`.
- `docs/model_cards/`: `baseline_rule_flood.md`, `baseline_rule_landslide.md`, `README.md`
  (all eight registered models), `scoreboard.json` (the numbers Stages 31-32 must beat). All
  written by code.
- `models/registry.py`: `baseline_rule` (its settings as `baseline_rule.json`), and `log()`
  stores several report files. Registered as `baseline_rule v1`; no live model changed.

## How to run

```bash
docker compose up -d db                        # live + replay databases
python -m evaluation --card all --register     # about 90 s; writes the cards and scoreboard
python -m evaluation --pack wayanad            # look at one pack, writes nothing
python -m evaluation --freeze --reason "..."   # only to change the test set on purpose
```

The scoring refuses to run if the labelled test events no longer match the fingerprint.

## Tests

`tests/test_evaluation.py`, 20 tests:
- split by time, 1,342 season days, fingerprint ignores order and dev years but sees any test
  change, a second freeze needs a reason;
- the step trick gives exactly `replay.baseline` levels on 2,000 random cells (NaN included);
- IMD day D = IMD D+1, three-day = D-1..D+1, on non-contiguous days; ERA5 needs 24 hours;
- pack-day counts, missing days, a pack the method cannot warn is "never warned";
- event hits, POD and its interval, season and confirmed days, PR-AUC, cell contingency, lead table;
- the harness has no writing SQL; no model, alert, delivery, console, feedback, pipeline or
  replay code imports it; cards carry the scoreboard numbers;
- database: the frozen fingerprint matches the labels, and the ERA5 rule recomputes the stored
  Stage 29 Himachal replays exactly (level, event cells at orange+, pack cells at orange+).

Full suite: 521 passed (501 before + 20) in 1 min 41 s, none skipped; ruff clean.

## Results (`docs/model_cards/`)

Flood, test 2015-2025, 15 disaster days:

| Method | Hits | POD [90%] | Season warn rate (all packs) |
|---|---|---|---|
| Stage 29 rule, IMD | 6 | 40% [20-60%] | 3.4% |
| Stage 29 rule, ERA5 | 3 of 14 | 21% [7-43%] | (ERA5 only where held) |
| Heavy-rain rule, IMD | 10 | 67% [47-87%] | 22.7% |
| Mumbai flood model v1 (in sample) | 7 of 7 | 100% | 62% of Mumbai's days |

Landslide, 64 test days, 48 on pack cells:

| Method | Hits | POD [90%] | Season warn rate |
|---|---|---|---|
| Stage 29 rule, IMD | 1 | 2% [0-6%] | 4.4% |
| Stage 29 rule, ERA5 | 0 of 16 | 0% | |
| Slope only | 46 | 96% [90-100%] | 80% (every day in the hills) |

What the numbers say:
- **Mumbai floods: the rain input decides.** With IMD the rule catches 6 of 7 test days, with
  ERA5 2 of 7, at the same thresholds. But IMD hits come with a median 63% of the city at
  orange, and both the heavy-rain rule and flood model v1 catch everything only by warning the
  whole city (flood model v1 is at orange on 62% of monsoon days).
- **Hill landslides: the thresholds do not transfer.** Three-day IMD rain on labelled landslide
  days has a median of 25 mm in Kullu + Mandi, 41 mm in Uttarakhand and 81 mm in Sikkim,
  against the Stage 15 yellow level of 124 mm fitted on Maharashtra landslides. No rain
  threshold of that size can catch them, IMD or ERA5. Stage 32 needs thresholds learned per
  region (and the region holdout defined here).
- **Glacier lake bursts** (Sikkim 2023, Kedarnath 2013) stay green or yellow under every rain
  method, as expected.
- **Lead time:** of the 2024-2025 forecast replays, only Mumbai 26 May and 19 Aug 2025 reached
  orange, both 2 days ahead and city-wide (254 and 466 cells); none on the day.

## Known limits

- IMD is used as a perfect forecast (rain after the morning of the day included): an upper
  bound. Real lead-time skill is only in the small forecast-replay table.
- Labels are catalogue-based, end mostly in 2017 and are unreviewed; 16 landslide test days touch
  no pack cell and cannot be scored on cells. "Unconfirmed" warnings are not proven false.
- Mumbai ward models are scored in sample (flood v1 trained on every labelled day; the
  landslide levels fitted on Maharashtra landslides including Mumbai's).
- Mumbai's ruled-out cell-days are all dry days, so FAR there is 0 for every method and says
  little.
- No reliability plot: the rule gives levels, not probabilities. Flood v1's probability is
  scored by PR-AUC only (0.007 against a base rate of 0.004).
- MLflow holds the cards as first written for `baseline_rule v1` (same numbers; the rain table
  and verdict wording were added after, and the rule's file did not change, so no new version).
- Full cards for the seven older models were not written (agreed scope); the index links their
  generated reports.

## Next

Stage 31: flood model v2 for Mumbai, scored on this test set against `scoreboard.json`: it must
catch Mumbai's flood days with a smaller warned share than the IMD rule and far fewer warning
days than flood v1. Stage 32 starts from the landslide finding above.

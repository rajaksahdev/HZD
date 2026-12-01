---
name: hazardlens-eval
description: How to backtest a HazardLens model and write its model card (docs/model_cards/MODEL.md) - time split, region holdout, POD/FAR/CSI/PR-AUC/Brier with intervals, reliability plot, baselines (heavy-rain rule, persistence, climatology, slope-only), a famous-events table (26 Jul 2005, 18 Jul 2021, 19 Aug 2025 ...) and MLflow registration. Use this whenever the user asks to evaluate, score, validate, backtest, hindcast, benchmark, compare or "check how good" the flood, heat, landslide, rain-correction, blend or any new model, asks for skill scores or a false-alarm rate, or wants a model card or results section for a report - even if they don't say "model card".
---

# Backtesting a HazardLens model and writing its model card

The point of a backtest here is an honest answer to "would this have warned the right wards,
early enough, without crying wolf?" A score that leaks the future, or that has no baseline
beside it, answers nothing. Negative results are results: write them down plainly.

## 1. Before computing anything

- Read the model's module (`models/<model>.py`) and its current report in `docs/` (for example
  `docs/flood_model.md`, `docs/heat.md`, `docs/landslide.md`, `docs/blend.md`) so the card
  extends what is known rather than contradicting it silently.
- Reuse the scoring helpers; don't re-implement them:
  - `models.forecast.contingency(fc, obs, threshold)` and `models.forecast.scores(h, m, fa)`:
    POD, FAR, CSI, frequency bias (NaN where undefined).
  - `models.forecast.csi_interval`: 90% interval by resampling whole **days**, because cells or
    wards on one day are not independent. Use the same day-block bootstrap for other scores.
  - `models.blend.reliability(prob, event)` (bins: cases, mean forecast, observed frequency) and
    `models.blend.brier(prob, event, clim)` (Brier and skill against climatology).
  - `sklearn.metrics.average_precision_score` for PR-AUC (rare events: prefer it to ROC-AUC).
- **Freeze the test set first.** Write the split into the card before looking at any test
  score. Tune only on train/validation. Score the test set once; if you change something
  after seeing it, say so in the card.

## 2. Splits

- **Time split, never random.** Train on earlier years, test on later ones (the repo uses
  train before 2024, test 2024-2025 for flood). Add a **forward, year-by-year** check: each
  year scored by a model trained only on earlier years.
- **Leakage guard:** an input may only use data that existed at issue time. IMD rain appears
  a day late; archived forecasts (Open-Meteo Previous Runs) exist only from 2024. Replays in
  `models/replay.py` show how.
- **Region holdout:** show the model works where it was not trained.
  - Grid models (landslide): whole 0.25 degree blocks per fold with `GroupKFold`, as in
    `models/landslide.py`.
  - Ward models: group wards (for example island city A-G versus western and eastern suburbs)
    and hold one group out at a time. With 24 wards, report per-group numbers, not just a mean.
- Report the counts behind every score (events, ward-days, cells). A CSI from 6 events needs
  its interval next to it.

## 3. Scores

| Score | What it answers | Notes |
|---|---|---|
| POD | share of real events warned | per threshold or level (orange and red) |
| FAR | share of warnings with no event | the false-alarm target is 50% per ward |
| CSI | hits / (hits + misses + false alarms) | with the day-bootstrap interval |
| PR-AUC | ranking quality for rare events | give the base rate beside it |
| Brier, Brier skill | probability accuracy vs climatology | lower is better; skill > 0 beats climatology |
| Season warn rate | share of all monsoon ward-days warned | the honest false-alarm check while labels lack wet-day negatives |
| Lead time | days ahead the first warning came | from replays, 0-3 days |

Use the model's real operating thresholds (flood: 0.25/0.5/0.75 for yellow/orange/red;
alerts go from orange), not a threshold picked on the test set.

## 4. Baselines (always at least one beside the model)

- Flood: the heavy-rain rule (`models.flood.rule`, 64.5 mm in 24 h, IMD "heavy").
- Rain forecasts: persistence, the raw multi-model mean, the uncorrected single models.
- Probabilities: climatology (base rate) for Brier skill.
- Landslide: slope alone.
- Heat: the fixed ERA5 percentile levels without correction.

If the model does not beat its baseline, the card says so in the first lines.

## 5. Reliability plot

For any probability output: bins of forecast probability against observed frequency, with the
case count per bin, the diagonal, and the climatology line. Save as SVG next to the card
(`docs/model_cards/<model>_reliability.svg`), in the style of `docs/blend_reliability.svg`
(matplotlib, `svg.hashsalt` fixed so reruns give the same file). Bins with fewer than ~20
cases are drawn but marked as thin.

## 6. Famous-events table

Days everyone in Mumbai remembers; a model that misses them loses trust whatever its CSI.
Use those that apply to the hazard and say how each was run (observed rain or replayed
forecast, lead):

| Date | Hazard | What happened | Run |
|---|---|---|---|
| 26 Jul 2005 | flood (+ landslide) | 944 mm at Santacruz | observed IMD |
| 18 Jul 2021 | flood + landslide | Chembur and Vikhroli landslides | observed IMD |
| 8 Jul 2024 | flood | city-wide waterlogging | replay, 0-3 days |
| 26 May 2025 | flood | early monsoon onset flooding | replay, 0-3 days |
| 19 Aug 2025 | flood | F-N and others flooded | replay, 0-3 days (also the e2e drill) |
| 23 Oct 2025 | heat | October heat | ERA5 hindcast |

Columns: wards reported flooded (from `labels/flood_events.csv`), wards warned at orange or
above, hits/misses/false alarms, and the lead time. All these runs are TEST runs.

## 7. The model card: `docs/model_cards/<model>.md`

```markdown
# <Model> - model card
Version: <registry label, e.g. flood_xgb v2> · Date: <YYYY-MM-DD> · Command: `<exact command>`
## Verdict             (3-5 lines: beats the baseline or not, main limit, fit for what)
## What it predicts    (target, unit, area, lead, levels and thresholds)
## Data                (sources and years, labels and their gaps; link docs/data_log.md)
## Split               (time split, forward years, region holdout; counts)
## Scores              (table: model vs baselines, with intervals and counts)
## Reliability         (the SVG and two lines on what it shows)
## Famous events       (the table above)
## Known limits        (label bias, small samples, what would change the verdict)
## Reproduce           (commands, seeds, MLflow version)
```

Numbers in the card come from code that writes them (add a `--card` or `--report` option to
the model's CLI), never typed by hand.

## 8. Register and finish

- Register via `models.registry.log(name, params=..., metrics=..., command=..., report=card)`,
  so the card is stored with the version. Careful: when the model files changed, `log` makes a
  new version **and moves the `current` alias to it**, so live runs use it. A pure backtest of
  unchanged files only re-indexes. If the backtest retrained anything, ask before registering;
  a model meant to replace the one in use goes through `feedback.cycle --promote` (operator
  password + 2FA).
- Add or update the card's line in `docs/ROADMAP.md`/stage note through the stage skill.
- Backtests never send alerts: any run written to the database stays `is_test`.

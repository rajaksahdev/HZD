# Model card: landslide susceptibility (Stage 10)

**Skeleton, not yet generated.** The region holdout has not been run: this copy of the repo has no
`data/` folder. Run `python -m models.landslide --report docs/landslide.md` and this file is
overwritten with every number filled in. Until then, the spatial-split scores below are copied
from `docs/landslide.md` (the Stage 10 run of 2026-11-19) and every region holdout value reads
_pending_.

## Model

- **What it gives:** a susceptibility score per 1 km cell of the box around the Mumbai
  Metropolitan Region and Raigad (72.75-73.85 E, 17.8-19.8 N): where landslides are likely, not
  when.
- **Model:** XGBoost on 7 features: `elev_mean_m`, `relief_m`, `slope_mean_deg`,
  `slope_p90_deg`, `steep_frac`, `river_km`, `rain_jjas_mm`. Trained on all 18590 land cells, 25
  of them with a reported landslide; classes are weighted, so the score ranks cells and is not a
  probability.
- **Files:** `data/processed/models/landslide_xgb.json` and its `_meta.json`, the map
  `data/processed/landslide/susceptibility.tif`; registered in MLflow as `landslide`.
- **Labels:** NASA Global Landslide Catalog events located to 1 km or better (plus any GSI export
  in `data/raw/gsi/`). The catalog comes from news reports, so it holds landslides that hit
  roads, railways and homes far more than those in forest.

## Intended use

- **For:** the Stage 15 landslide risk map, which combines this score with recent rain, and for
  ranking which hillsides of the area to look at first.
- **Not for:** single slopes or buildings (cells are 1 km), places outside the box, or calling a
  cell safe: a low score often means only that no landslide there was reported.

## Evaluation: spatial split (existing scores)

Cells scored by models that never saw their 0.25 degree block (5 folds over the whole box). Same
numbers as `docs/landslide.md`.

| Method | PR-AUC | 90% range | Recall, top 10% | Recall, top 20% |
| --- | --- | --- | --- | --- |
| XGBoost, terrain and rain (final) | 0.004 | 0.002 to 0.009 | 14 of 25 (56%) | 17 of 25 (68%) |
| random forest, terrain and rain | 0.004 | 0.002 to 0.009 | 15 of 25 (60%) | 19 of 25 (76%) |
| XGBoost, plus land cover | 0.021 | 0.009 to 0.051 | 17 of 25 (68%) | 18 of 25 (72%) |
| XGBoost, plus land cover and road distance | 0.031 | 0.010 to 0.067 | 18 of 25 (72%) | 19 of 25 (76%) |
| slope only (90th percentile slope) | 0.003 | 0.001 to 0.007 | 5 of 25 (20%) | 10 of 25 (40%) |

A random ranking scores PR-AUC 0.0013 and recall 10% / 20%.

## Evaluation: region holdout

The box is cut in two at 19.05 N, an edge between rows of the spatial split's blocks and close to
the Raigad-Thane district line; cells inside a Mumbai ward stay north. Each method is trained on
one half only and scored on the other, so the south's scores come from a model that never saw
Raigad. Next to them, the spatial split's scores of the same cells, whose models had seen the
rest of their own half.

| Half | Land cells | Landslide cells | Random guess PR-AUC |
| --- | --- | --- | --- |
| North: Mumbai, Thane and southern Palghar | _pending_ | _pending_ | _pending_ |
| South: Raigad and the western Pune ghats | _pending_ | _pending_ | _pending_ |

PR-AUC depends on how common landslide cells are, so compare each half's scores with its own
random guess. Recall in the top 10% / 20% is the share of the half's landslide cells in its most
susceptible 10% / 20% of land (for the spatial split, of the land in their fold, as in the table
above).

### Tested on the north, trained on the south only

| Method | PR-AUC, spatial split | PR-AUC, other half only | 90% range, other half only | Top 10%, spatial split | Top 10%, other half only | Top 20%, spatial split | Top 20%, other half only |
| --- | --- | --- | --- | --- | --- | --- | --- |
| XGBoost, terrain and rain (final) | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ |
| random forest, terrain and rain | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ |
| XGBoost, plus land cover | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ |
| XGBoost, plus land cover and road distance | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ |
| slope only (90th percentile slope) | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ |

### Tested on the south, trained on the north only

| Method | PR-AUC, spatial split | PR-AUC, other half only | 90% range, other half only | Top 10%, spatial split | Top 10%, other half only | Top 20%, spatial split | Top 20%, other half only |
| --- | --- | --- | --- | --- | --- | --- | --- |
| XGBoost, terrain and rain (final) | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ |
| random forest, terrain and rain | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ |
| XGBoost, plus land cover | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ |
| XGBoost, plus land cover and road distance | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ |
| slope only (90th percentile slope) | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ |

## Reading the holdout

- **Final model, tested on the north (trained on the south only):** _pending_
- **Final model, tested on the south (trained on the north only):** _pending_
- **Slope alone on the north:** _pending_
- **Slope alone on the south:** _pending_
- If the final model stays well above a random guess and above slope alone when a half is held
  out, it does not depend on having seen that half. If it falls to a random guess on a half, its
  spatial-split score there came from that half's own landslides.

## Limits

- **Few landslide cells per half,** so one or two cells move these scores a lot; the 90% ranges
  come from resampling the half's blocks.
- **The halves differ in what was reported.** The catalog's landslides cluster on hillside
  settlements, roads and railways in Mumbai and Thane, which the more rural south has fewer of.
  A drop across halves can mean a different inventory as much as a model that does not travel.
- **Monsoon rain differs between the halves.** Trees cannot extrapolate: rain values outside the
  training half's range all get the edge value.
- **The line is not the district boundary.** Belapur and Nerul (Navi Mumbai, Thane district) fall
  south; the Pune district ghats (Lonavala, Mulshi) are in the south half and those near Malshej
  in the north. Cells either side of the line are neighbours and no gap is left between them.

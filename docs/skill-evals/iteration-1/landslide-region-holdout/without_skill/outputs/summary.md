# Final message (saved by the coordinator from the run's report)

Added the region holdout to the Stage 10 evaluation plus a model card skeleton at docs/landslide_card.md. Not run on real data (no data/). Tests on made-up data: test_landslide.py, test_registry.py, test_landslide_risk.py, 26 passed; ruff clean. Nothing committed.

Split at 19.05 N: north (Mumbai, Thane, southern Palghar), south (Raigad, western Pune ghats). Cells inside a Mumbai ward stay north. 19.05 N is a 0.25 deg block edge, believed close to the Raigad-Thane line (from memory, unchecked offline). Known mismatches stated: Belapur and Nerul fall south; Pune ghats on both sides.

Evaluation (models/landslide.py): both directions; every existing method (final XGBoost, random forest, land-cover and road variants, slope only) trained on one half, scored on the other. Each half: PR-AUC with 90% block-resampled range, recall in top 10% and 20%, random-guess score; existing spatial-split score of the same cells beside it (halves add up to the pooled numbers). Half with no landslide cells -> "not scored"/"n/a".

Real run: `python -m models.landslide --report docs/landslide.md` also writes docs/landslide_card.md (--card changes path); report gets a "Region holdout" line; MLflow gets north_/south_holdout_pr_auc and _recall_10.

Skeleton now: existing spatial-split scores copied from docs/landslide.md (2026-11-19 run); holdout values "_pending_"; a test checks skeleton headings match the generated card.

Expect wide ranges (25 landslide cells); a drop may partly reflect the news-based catalog. Real run does 8 extra fits; range resampling rewritten ~2x faster with identical results; landslide tests now ~50 s instead of 16 s. README entry added.

Files: models/landslide.py, tests/test_landslide.py, docs/landslide_card.md (new), README.md.

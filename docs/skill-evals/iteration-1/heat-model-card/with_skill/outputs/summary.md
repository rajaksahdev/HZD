# Final message (saved by the coordinator from the run's report)

The backtest and model-card generator for the Stage 9 heat model are built and tested. No data/ in this checkout, so no real docs/model_cards/heat.md yet; everything was run on a made-up dataset; no real scores invented.

Real run later: `python -m models.heat --card docs/model_cards/heat.md --test 2025-01-01 2025-12-31 --forward 2025 2026` -> writes docs/model_cards/heat.md and docs/model_cards/heat_reliability.svg; every number from code.

What the backtest does
- Scores the saved heat.json exactly as a live run uses it (logic moved into a new heat.predict(), which compute() also calls); per ERA5 cell-day as in Stage 9.
- Time split from the command line; stops if the test overlaps the fitting period or the 1991-2020 threshold years; card lists the leakage checks.
- Forward years: each scored with the correction refitted only on archived days before it.
- Region holdout: correction refitted without one ward group (island city A-G, western suburbs, eastern suburbs), scored on that group, beside the saved correction's numbers.
- Scores: POD, FAR, CSI, frequency bias at yellow/orange/red; MAE and bias; 90% intervals from resampling whole days using models.forecast and models.blend helpers; Brier and Brier skill vs 1991-2020 and 10-years-before climatologies; PR-AUC with base rate; warn rate by IMD season.
- Baselines: fixed levels on uncorrected forecasts (multi-model mean main, each model alone), live-available persistence (ERA5 six days back), climatology; ERA5 day-before as reference only. Verdict compares on the same resampled days: better / worse / not distinguishable.
- Reliability SVG (identical on rerun, thin bins marked) and a famous-events table with 23 Oct 2025 plus the three hottest test days.
- --synthetic: card titled "SYNTHETIC DEMO - NOT REAL SCORES", refuses docs/model_cards/, never registered.

Synthetic demo: scratchpad/heat_card_demo/heat.md and heat_reliability.svg (copied to outputs/synthetic_demo/). Without data the real path prints heat.json not found and exits 1; overlapping test period refused.

Checks: tests/test_heat_card.py (13) and existing heat tests: 22 passed, 2 database tests deselected; ruff clean.

Before you rely on it
- The real verdict may not flatter: docs/heat.md gives 2025 orange CSI 0.22 corrected mean vs 0.02 uncorrected mean, 0.40 uncorrected ECMWF, 0.44 ERA5 yesterday; likely beats the main baseline but loses to plain ECMWF (expectation, not a result).
- Lead time: Open-Meteo's archive stitches newest runs, so scores are for under ~1 day lead; a clean day-ahead test needs temperature/humidity/wind from Previous Runs (fetched only for rain now).
- MLflow: --register off by default; registry.log ignores the report when model files are unchanged, so the card wouldn't be stored; needs a small registry.py change (not made).
- No docs/ROADMAP.md in this checkout; nothing committed.

Files: models/heat_card.py (new), models/heat.py (predict() and --card/--forward/--synthetic/--register), tests/test_heat_card.py (new).

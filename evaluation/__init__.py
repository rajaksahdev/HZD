"""Evaluation harness (Stage 30): one way to score any warning method on the frozen test set.

What it answers, per region pack and hazard: would the method have put the place where a
disaster happened at orange or red that day, how much else it put at orange to do so, and how
often it would have warned over a whole monsoon season.

testset.yaml  the frozen split (dev before 2015, test 2015-2025) and a fingerprint of its events
data          read-only inputs: cells, labelled events, IMD and ERA5 rain, stored replays
methods       the warning methods: Stage 29 rule on IMD or ERA5, heavy-rain rule, slope only,
              and the Mumbai ward models v1 (flood XGBoost, landslide thresholds)
scores        pure scoring: event hits, warned share, season warning rate, POD/FAR/CSI with a
              day-block interval, PR-AUC, lead time
card          model cards and docs/model_cards/scoreboard.json, written from the numbers

Nothing here writes to the live or replay database, and no score feeds a model's training.

python -m evaluation --freeze                       write the fingerprint (first time only)
python -m evaluation --card all --register          score, write the cards, store in MLflow
"""

# Feedback loop (Stage 20)

Plan: "Compare reports with predictions; drift check; manual retraining with a short report;
promotion only if better." Done when: "One retraining cycle documented."

**Status: met, with no new labels yet.** The first cycle (`docs/feedback/cycle-20261123-1629.md`,
23 November 2026) ran every step:
- No citizen report had been validated, so the retrained candidate is the model in use and
  the decision is "no change".
- The drift check found the 2025 monsoon's rain inputs a little drier than earlier years
  (PSI 0.13 to 0.16, worth a look, not drifted).
- It showed the over-warning plainly: the model would flag 43% to 60% of ward-days in every
  monsoon since 2005.
- The promotion path itself (a better candidate put in use, a worse one refused) is tested with
  synthetic cycles (`tests/test_feedback.py`).

## One cycle

```bash
python -m feedback.cycle --run --report docs/feedback/cycle-DATE.md    # about 3 minutes
python -m feedback.cycle --promote CYCLE_ID --operator NAME           # only if the rule passed
```

1. **New labels:** citizen reports an operator validated (Stage 19), one label per ward-day
   (flooded if any validated report says so).
   - TEST reports count only with `--include-test`.
   - A report waits for a later cycle until IMD has published the rain for the day after it,
     which the rain features need.
2. **Compare:** the model in use against those labels: floods caught and missed, false alarms,
   Brier score, per ward.
3. **Drift:** the latest monsoon against the earlier ones on disk.
   - **Inputs:** the population stability index (PSI) of each input. Under 0.1 is stable,
     0.1 to 0.2 is worth a look, over 0.2 has drifted.
   - **Outputs:** the share of ward-days the model would flag in each season.
4. **Retrain:** the Stage 5 procedure on the labels plus the new ones. The model in use and the
   candidate are scored the same way:
   - trained on years before 2024 and tested on the same held-out 2024-2025 labels;
   - refitted on all their labels and counted for how many ward-days they would warn in the
     2025 monsoon.
5. **Decide** by a fixed rule, written before any candidate existed. Promote only if the
   candidate:
   - catches at least as many held-out floods;
   - lowers the Brier score by at least 0.002;
   - and warns on no more than 5% more ward-days.

   With no new labels there is nothing to promote.

Every cycle keeps its record in `data/feedback/<id>/`: the candidate model, `cycle.json` and the
report. Nothing in use changes until a person promotes it.

## Promotion

`--promote` checks, in this order:
- that the cycle's rule passed;
- that it was not promoted before;
- the operator's password and authenticator code (Stage 13).

It then copies the candidate into `data/processed/models/` and registers it in MLflow as the new
`current` flood version (Stage 15), with its held-out scores and the cycle report. The earlier
version stays in MLflow for a rollback, and every risk run names the version it used.

## Why the warning count is part of the rule

On the held-out labels the model in use looks perfect: 16 of 16 floods caught, no false alarms,
Brier 0.003. The held-out labels are flood days and dry days only (Stage 5), so they cannot show
the problem. Over the whole 2025 monsoon the same model warns on 1,662 of 2,928 ward-days.

A candidate that learns from validated "no flooding here" reports on wet days is what would
lower that count. So the rule rewards fewer warnings, provided no held-out flood is lost.

## What the loop needs to do its job

- **Validated reports.** "No flooding here" reports on heavy-rain days are the labels the flood
  model has never had (Stage 5), so a person must review reports with
  `python -m reports.review`.
- **The 2026 monsoon,** for reports on wet days and an IMD season to measure drift against.
- **BMC waterlogging records,** which would do the same job faster.

## Limits

- **The rule is a guard, not a statistical test.** With 20 held-out ward-days, a Brier
  difference of 0.002 is within noise. As more labels arrive, the rule should move to a
  bootstrap interval.
- **Drift is measured season against season,** on rain and tide only. The ward features are
  fixed, so they cannot drift.
- **Retraining is by hand,** as the plan asks. No cron job retrains or promotes anything.
- **No rollback command.** Rolling back means restoring an earlier version's files from MLflow
  by hand.

# Ensemble uncertainty (Stage 33)

One forecast says "80 mm tomorrow". An ensemble says "in 12 of 50 futures, more than 115 mm".
This stage gives HazardLens that second kind of answer, in two ways.

## 1. Live: real ensembles, collected every day

```bash
docker compose up -d db
python -m pipelines.sources.ensemble          # every pack; once a day after 13:30 IST
python -m models.ensemble --live --pack mumbai   # chances from the latest run (TEST)
```

- **What it fetches.** ECMWF IFS ENS (control + 50 members) and NCEP GEFS (control + 30), both
  0.25 degree, 7 days ahead. They come through Open-Meteo's Ensemble API, for every query cell
  of every pack.
- **Where it goes.** Each member's rain is summed into IMD days (the 24 h ending 08:30 IST) and
  stored in `forecast_member_days` (migration 005). A day is kept only if its whole window
  starts after the run began.
- **Why daily.** Open-Meteo keeps **no archive of past ensemble runs**. On 2026-12-08 the Single
  Runs and Previous Runs APIs were empty for every ensemble model back to 2024. So a day that is
  not fetched is lost.
- **Which run.** The run comes from the model's `meta.json`, read before and after the request.
  The download is repeated if a new run arrived in between.
- **What `--live` writes.** `data/processed/ensemble/<pack>_<run>.json`, marked `"test": true`:
  - the chance of a heavy (64.5 mm) and a very heavy (115.6 mm) day per query cell, for the
    next three IMD days, with both models' 82 members pooled;
  - the median rain per query cell;
  - the res-8 cells at orange or worse in at least half of the members, through flood v2
    (Mumbai) or landslide v2 (hills). This needs the last days of observed rain: `imd_rt` in
    India, ERA5 in Nepal (about 6 days late, so it is usually missing there).
- **Not corrected.** The members are raw. Models like these under-count Mumbai's extremes
  (Stage 29a).
- **Not scored yet.** The live part can be scored only once a monsoon has been collected.

## 2. Past: scenarios from one run and its 2026 errors (scored)

The labelled events have no real ensemble, so `models/ensemble.py` builds 50 rain scenarios
around the one ECMWF run held for each day (Single Runs, 00 UTC):

1. **Fit on 2026 only.** For June–September 2026, the season after the frozen test set:
   - the run's rain f for leads 1–3 (IMD days);
   - against observed rain o: IMD's real-time grid (`imd_rt`) in India, ERA5 in 03 UTC days in
     Nepal.
2. **Error by forecast size.** e = log(1 + o) − log(1 + f), per pack, lead and bin of f
   (0, 1, 5, 15, 35, 65 mm; a bin with fewer than 30 pairs joins the one below).
3. **Patterns of real days (Schaake shuffle).**
   - Every 2026 error becomes a rank within its bin.
   - Scenario k takes all the ranks of one real 2026 day, so a day that was wetter than
     forecast stays wetter in every nearby cell and on all three days.
4. **Rain scenario.** o_k = exp(log(1 + f) + Q(u_k)) − 1.
5. **Model refits.** `--bootstrap` makes 50 refits:
   - flood v2, on dev years drawn with replacement;
   - each pack's landslide v2 fold, on the other packs' years drawn the same way.

   The levels stay those of the fitted models. Scenario k runs through refit k, so the chance
   carries both rain and model uncertainty.

```bash
python -m pipelines.ingest --region mumbai --source single_runs --sample 6 --start 2026-06-01 --end 2026-09-30
python -m pipelines.ingest --region mumbai --source imd_rt --start 2026-06-01 --end 2026-10-04
python -m models.ensemble --fit          # data/processed/models/rain_scenarios.json
python -m models.ensemble --bootstrap    # data/processed/models/ensemble_bootstrap.json (1 min)
python -m evaluation.ensemble            # docs/model_cards/ensemble_uncertainty.md
```

### Sampled cells

Open-Meteo counts every location in a request as one call. A whole monsoon of daily runs for
all 230 query cells would be about 84,000 calls, more than eight days of the free tier. So
`--sample N` keeps N query cells per pack, chosen in two steps:

1. the cells with the most labelled event days;
2. then cells as far as possible from those already chosen.

Mumbai keeps all 6 and each hill pack keeps 4: 26 cells, about 9,500 calls for three monsoons.

## Rules this keeps

- **No scored data in the fit.** The scenarios are fitted on 2026 only. The test set ends in
  2025, and `tests/test_ensemble.py` checks it.
- **Refits use dev data only.** The bootstrap reads only the dev years the models were trained
  on.
- **Nothing reaches alerts.** The live output is TEST. `models/ensemble.py` imports nothing from
  evaluation, alerts, delivery or the console (tested). Stages 37 and 41 may show the chances to
  an operator.

Results and limits: [model card](model_cards/ensemble_uncertainty.md).

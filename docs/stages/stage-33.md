# Stage 33: Ensemble uncertainty

Date: 2026-12-08 · Status: done, committed 2026-12-08

Plan accepted on 2026-12-08 ("Full plan", "I run it myself"):
1. live ECMWF + GEFS members, collected daily;
2. 50 rain scenarios per past run, fitted on the 2026 monsoon only;
3. both through flood v2 and landslide v2, plus model refits;
4. scored on the 2024–2025 monsoons, with a model card.

## What was found before building

- **No archive.** Open-Meteo keeps no past ensemble runs. The Single Runs and Previous Runs
  APIs were empty for every ensemble model and month back to 2024. Previous Runs is also empty
  for the deterministic `ecmwf_ifs` in 2024, so Single Runs is the only source of as-issued past
  forecasts.
- **Cost.** All 230 query cells for three monsoons would have been about 84,000 calls (more
  than 8 days of the free tier). The plan said "about 1,500 calls"; that counted requests, not
  Open-Meteo's per-location calls. Fixed with a sample of query cells: about 9,500 calls,
  fetched in 1 hour, no rate-limit stop.
- **A better truth for 2026 (a change from the plan).** The plan said ERA5. IMD's real-time daily
  grids for 2026 exist (imdlib, about 70 KB a day), and ERA5 badly under-counts Mumbai's heavy
  rain (Stage 29a). So the 2026 truth is IMD real-time in India and ERA5 only in Nepal, outside
  IMD's grid.

## What changed

- **`pipelines/sources/ensemble.py`, new source `ensemble`.**
  - ECMWF IFS ENS (control + 50) and NCEP GEFS (control + 30), 0.25 degree, 7 days.
  - The run is read from `meta.json` before and after each request; the download is repeated if
    a new run arrived.
  - Each member's rain is summed into IMD days. A day is kept only if its whole window starts
    after the run.
  - Daily command: `python -m pipelines.sources.ensemble` (all packs). Left out of
    `--source all`.
- **`api/migrations/005_ensemble.sql`.** Table `forecast_member_days`, plus its entry in
  `pipelines/series.py`.
- **`pipelines/sources/imd_cells.py`.** `ingest_realtime` adds source `imd_rt` (current-year
  real-time grids, preliminary). It refuses Nepal.
- **`pipelines/sources/single_runs.py`.**
  - `--sample N` keeps N query cells per pack: event cells first, then the farthest cells.
  - A sampled run gets its own raw file (`_sN`); a day whose full-pack file exists reads that
    file instead.
  - It waits 10 minutes on Open-Meteo's hourly limit, as era5 does.
- **`models/ensemble.py`.**
  - IMD days from hourly runs, pairs, the error model by forecast size and lead, ranks and the
    Schaake shuffle, scenarios and chances.
  - Daily paths (observed up to day R, scenarios after), flood and landslide inputs exactly as
    the harness reads them, levels with HAND and slope steps.
  - Year bootstrap refits (50 per model and fold).
  - `--live` output is marked TEST.
  - The Stage 29 slope steps are copied, because models never import `replay`; a test checks
    they match.
- **`evaluation/ensemble.py`.**
  - Scores: Brier score and skill, a reliability table and CRPS on rain; orange on event days
    and season warn rates on levels.
  - Writes `docs/model_cards/ensemble_uncertainty.md`.
  - Also run by `python -m evaluation --card all`, and listed in the model-card index.
- **Packs.** `imd_rt` and `ensemble` added to `sources` in the six `region.yaml` files and to the
  `Source` literal.
- **Data loaded:**
  - Single Runs for June–September 2024, 2025 and 2026 on 26 sampled cells (2,203 raw files in
    all);
  - IMD real-time for 2026-06-01..10-04 (126 days);
  - ERA5 for Nepal, June–October 2026;
  - the first live ensemble run (2026-12-07 18 UTC).

## How to run

```bash
docker compose up -d db
python -m pipelines.sources.ensemble       # every day, after 13:30 IST
python -m models.ensemble --live --pack mumbai
python -m models.ensemble --fit            # 20 s
python -m models.ensemble --bootstrap      # 1 min
python -m evaluation.ensemble              # 42 s, writes the card
```

## Tests

**`tests/test_ensemble.py`, 26 tests, offline except where they read repo files:**
- **IMD days:**
  - the day ends at 03:00 UTC;
  - a run keeps only whole days after its start;
  - a day with a missing hour is dropped.
- **Error model:**
  - small bins join the one below;
  - the fit recovers a known log error;
  - ranks rise with the error and stay inside (0, 1);
  - zero error gives back the forecast, and scenarios never go below 0;
  - each scenario borrows one real day's ranks (same seed, same draws), and an unknown cell
    takes the nearest known one.
- **Chances and paths:**
  - a chance is the share at or above the threshold;
  - observed days come before the run and scenarios after;
  - flood and landslide inputs fall on the right days;
  - normals divide;
  - steps and "never warn" cells work;
  - the slope steps match the Stage 29 rule;
  - bootstrap draws take whole years.
- **Stage rules:**
  - the fit season is after the frozen test set, and the scored seasons are inside it and after
    the first archived run;
  - `models/ensemble.py` imports nothing from evaluation, alerts, delivery or the console;
  - the live output is marked TEST.
- **Scores:**
  - CRPS equals its definition;
  - Brier score, reliability and skill with an interval.
- **Sources:**
  - the ensemble parser sums IMD days per member, drops impossible values and the day they fall
    in, and keeps only days after the run;
  - member names map to numbers;
  - `ensemble` stays out of `all`, and `--sample` is refused for other sources;
  - the sampler is deterministic, starts at the centre without labels, then spreads;
  - `imd_rt` refuses Nepal and labels its rows.

**Full suite:** 626 passed, 2 skipped (by design, Nepal) in 1 min 35 s. Ruff check is clean. Format is clean except
`tests/test_evaluation.py`, the known hook-versus-venv mismatch.

## Results (`docs/model_cards/ensemble_uncertainty.md`)

**Rain, 2024–2025, out of sample.** Skill is Brier skill against 2000–2014 climatology:

| | Single run | Scenarios |
|---|---|---|
| Mumbai, 64.5 mm, leads 1–3 | 0.02, −0.00, −0.02 | **0.32, 0.27, 0.27** (90% intervals all above 0.14) |
| Mumbai, 115.6 mm, leads 1–3 | −0.03, −0.12, −0.26 | 0.16, 0.01, −0.18 |
| Hill packs, 64.5 mm, leads 1–3 | −0.09, −0.08, −0.20 | 0.09, 0.15, 0.04 |
| Hill packs, 115.6 mm, leads 1–3 | −0.53, −0.22, −0.89 | −0.09, −0.08, −0.08 |

- **Rain amount.** The scenarios' CRPS is 25–37% below the single run's error in every pack and
  lead (Mumbai lead 1: 11.2 mm against 14.8 mm).
- **Reliability.** Chances up to about 0.7 come true about as often as they say. The top bins
  are overconfident: 0.97 gives 0.73 at 64.5 mm. At 115.6 mm, chances of 0.3 and above come true
  about half as often as stated.

**Levels on event days (sampled cells).**
- **Mumbai:** 2 flood days. Observed rain puts both at orange. The single run puts 1, 2 and 0 at
  orange at leads 1, 2 and 3; the scenarios' mean chance is 0.66, 0.53 and 0.31. City warn rate
  at a chance of 50% or more is 6–7% of season days (single run 2–6%).
- **Nepal:** 60 landslide days.
  - Hits: chance ≥ 50% catches 30, 28 and 30; the single run catches 28, 26 and 20; observed rain
    catches 32.
  - Warn rate: 75–77% of season days have some sampled cell at that chance, against 59–70% for
    the single run.
- **The other hill packs:** landslide v2 puts some sampled cell at orange on 66–99% of season
  days, from observed rain and forecasts alike. This is the Stage 32a negative result (the model
  is close to slope-only), not something the scenarios add.
- **Model refits** lower the event chances by 0.00–0.04. Rain is most of the uncertainty here.

## Known limits

- **Not a real ensemble.** The scenarios spread one run by its 2026 errors. They cannot tell an
  uncertain day from a confident one. The live members can, and need one collected monsoon
  (2027) to be scored.
- **One season of errors.** The 2026 truth in India is IMD's preliminary real-time grid, while
  2024–2025 are scored against the finished grid.
- **Sampled cells only:** 6 in Mumbai and 4 per hill pack. Heavy days are rare in the hill
  cells, and the hill rows for 115.6 mm hold 17–18 days.
- **Raw live members.** They are not corrected against IMD.
- **Nepal day windows.** Nepal reads ERA5 in 03 UTC days here, while the harness reads IST
  days.
- **No more Nepal ERA5 before June.** The first two weeks of June have no level rows there.
- **Hill orange levels are not usable as warnings.** The model problem is still open (GSI
  zonation BLOCKED, NEEDS_FROM_ME item 3).

## Next

- **Stage 34:** safe places (a draft plan was shown on 2026-12-08).
- **Daily collection.** Run `python -m pipelines.sources.ensemble` every day; score the live
  ensemble after the 2027 monsoon.
- **Showing the chances.** The chances could appear in the console and command center
  (Stages 37 and 41), always as TEST until an operator approves.

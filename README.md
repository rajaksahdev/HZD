# HazardLens

Multilingual early-warning and action platform for floods, heat and landslides. Pilot: Mumbai,
24 administrative wards. Decision-support prototype: official warnings remain with IMD, NDMA and
state authorities.

New here? Read `CLAUDE.md` (a two-minute overview). The plan from Stage 24 on is in
`docs/ROADMAP.md`; what it needs from you is in `docs/NEEDS_FROM_ME.md`.

## Setup on a new laptop

Needs Git, Python (any 3.x; the script installs 3.11 itself) and Docker Desktop running.
On Windows use Git Bash or WSL2.

```bash
git clone <repo> && cd hazardlens
bash start.sh          # venv, hooks, PostGIS + Redis, loads the 24 wards
source .venv/Scripts/activate    # .venv/bin/activate on Linux/macOS
pytest
```

Then fill in `.env`. The database listens on host port 5433 (set `DB_PORT` to change it).
The database image is built locally (PostGIS plus pgvector, `docker/db/`); on a laptop set up
before Stage 17, run `docker compose up -d --build db` once. The data volume is kept.
No account is needed for the demo; the empty account fields in `.env` are for later stages.

## Run the demo

```bash
python -m scripts.demo --serve     # build everything missing, check it, open http://localhost:8000
```

`scripts/demo.py` runs every stage below in order: static ward features, IMD rain for each label
year, Open-Meteo forecasts for 2024-2025, the tide and rain-correction models, the flood model,
today's flood and heat runs, hindcasts of 19 August 2025 (flood) and 23 October 2025 (heat),
the Stage 7 replays, the Stage 10 landslide model, the Stage 11 blend and trust levels and the
Stage 12 population, shelters, hospitals and routes, the Stage 13 alert engine on the
replayed 19 Aug 2025 runs, one poll of the official SACHET feed, and the Stage 15 landslide rain
levels, today's landslide run and an 18 July 2021 landslide hindcast with its routes, and the
Stage 16 heat alerts of 23 October 2025 with one of them in English, Hindi and Marathi, as
text, picture cards and audio. Every model it trains is registered as an MLflow version. It
then checks that the API answers for all 24 wards, that flood, heat and landslide runs each
have people at risk and routes, that every model on disk is a registered version, that one
alert renders in three languages with audio, and that the map is built. Steps already built are
skipped, so an interrupted run resumes; `--force` rebuilds all, `--skip-replay` leaves out
Stage 7. The first run downloads about 1.4 GB (Stage 15 added 240 MB of IMD years, Stage 16
435 MB of voices, Stage 17 470 MB for the embedding model). Timed on a fresh copy on
23 November 2026: about 53 minutes of work. Open-Meteo limits downloads per hour, and the step
that fetches five years of forecasts from six models hit that limit: count on up to an hour
more, waiting. If a step stops with "429", wait half an hour and run the demo again: it
resumes where it stopped;
if a download fails, run it again. Reports from a demo run go to `data/demo/`.
Results and limits: `docs/report_sem1.md` (Semester 1), `docs/report_sem2.md` (Semester 2).

## Data pipeline (Stage 1)

```bash
python -m pipelines.run --start 2025-07-18 --end 2025-07-21   # rebuild any date range
python -m pipelines.run --days-back 2 --days-ahead 2          # the scheduled run
python -m pipelines.run --start 2025-07-20 --no-fetch         # rebuild clean data from raw only
```

- Raw zone: `data/raw/{source}/YYYY/MM/DD/`, never edited; every file is logged with its checksum
  in `data/raw/manifest.jsonl`.
- Clean zone: `data/processed/{source}/YYYY/MM/DD.nc`, on the 0.1° pilot grid, time in UTC.

| Source | Key | What | Account |
|---|---|---|---|
| Open-Meteo | `openmeteo` | Hourly forecast from 6 models: rain, temperature, humidity, wind | none |
| Open-Meteo marine | `tide` | Hourly sea level near Mumbai harbour | none |
| CHIRPS v3 | `chirps` | Daily rainfall, 0.05°, about a month behind | none |
| IMD gridded | `imd` | Daily rainfall, 0.25° | none |
| IMERG, GSMaP_NOW, ERA5, MOSDAC | not built yet | | needed |

Schedule (Linux/WSL cron, hourly):

```
5 * * * * cd /path/to/hazardlens && .venv/bin/python -m pipelines.run --days-back 2 --days-ahead 2 >> data/cron.log 2>&1
```

On Windows, create a Task Scheduler task that runs
`.venv\Scripts\python.exe -m pipelines.run --days-back 2 --days-ahead 2` from the project folder.

## Validation and QC (Stage 2)

Every dataset is checked before it is written to the clean zone:

- **Schema:** variables, dimensions, units, pilot grid and time steps. A failure is an error and
  the file is not written.
- **Range:** values outside physical limits for Mumbai are set to missing and counted.
- **Gap:** missing time steps and missing values are reported.

Range and gap findings are appended to `data/processed/qc_log.jsonl`.

```bash
python -m pipelines.qc --start 2025-06-15 --end 2025-08-31     # re-check clean files, list missing days
python -m pipelines.anomaly --start 2025-06-15 --end 2025-08-31 --report docs/qc_report.md
```

The second command trains an Isolation Forest on hourly series and reports how many injected
spikes, flat lines and drifts it catches. Results are in `docs/qc_report.md`. The detector is not
yet applied to live data: there are no station feeds to apply it to.

## Labels and static features (Stage 3)

```bash
python -m pipelines.static                  # terrain, drains and land cover per ward -> CSV and PostGIS
python -m pipelines.labels                  # validate labels/flood_events.csv and print a summary
python -m pipelines.labels --dry-days 2024  # list dry monsoon days in a year
```

- **Static features** (`ward_static` table, `data/processed/static/ward_features.csv`): area,
  elevation, share of land below 5 m, slope, distance to the nearest mapped waterway, waterway
  length per km², and built-up, green, water and wetland shares.
- **Flood labels** (`labels/flood_events.csv`, kept in git): one row per reported flooding of a
  ward on a date, with the source link. Add rows by hand; the validator checks ward ids, dates,
  sources and that each point lies in the ward named. See `docs/labels.md` for the rules and
  limits.

## Forecast core (Stage 4)

```bash
python -m pipelines.run --start 2024-05-30 --end 2024-10-01 --sources openmeteo,imd   # backfill
python -m models.forecast --train 2024-06-01 2024-09-30 --test 2025-06-01 2025-09-30     --report docs/forecast_skill.md
```

Scores daily rain from ECMWF, GFS and ICON, their average, and the average after quantile-mapping
bias correction, against IMD observed rain and a persistence baseline. The skill table (POD, FAR,
CSI) is in `docs/forecast_skill.md`. The learned correction is saved to
`data/processed/models/rain_quantile_map.json`. The pySTEPS baseline is not run: it needs IMERG
or GSMaP rain maps, which need accounts.

## Flood model (Stage 5)

```bash
python -m pipelines.run --start 2005-05-15 --end 2005-10-05 --sources imd   # IMD rain per label year
python -m models.tide --fit 2023-01-01 2024-12-31 --check 2025-01-01 2025-10-31
python -m models.flood --test-from 2024 --report docs/flood_model.md
python -m models.flood --predict 2025-08-19       # hindcast every ward on a past day
```

- **Tide** (`models/tide.py`): Open-Meteo sea level only starts in 2023, so a harmonic fit on
  2023-2024 predicts the astronomical tide for any date. Checked on 2025: daily high tide off
  by about 0.10 m. Storm surge is not included.
- **Flood model** (`models/flood.py`): XGBoost on IMD rain around the day, the day's high tide
  and the Stage 3 ward features, one row per labelled ward-day. Scored on held-out years
  (train before 2024, test 2024-2025) and year by year (each year trained only on earlier
  years), against a heavy-rain rule. It also counts how often each would warn over a whole
  monsoon season, which is the honest false-alarm check while all labelled negatives are dry
  days. Results: `docs/flood_model.md`. Saved model: `data/processed/models/flood_xgb.json`.
- **Current state:** the model warns on about three times as many days as the heavy-rain rule,
  because the labels have no heavy-rain day on which a ward stayed dry. It needs reviewed
  labels and BMC waterlogging lists before it is better than the rule.

## API and map (Stage 6)

```bash
python -m pipelines.run --days-back 4 --days-ahead 1 --sources imd,openmeteo
python -m models.risk --date today --rain forecast         # today's flood risk -> PostGIS
python -m models.risk --date 2025-08-19 --rain observed    # a past flood day (hindcast, TEST)
python -m models.risk --list                                # runs in the database
cd web && npm ci && npm run build && cd ..                  # build the map once (needs Node)
uvicorn api.main:app --port 8000                            # map at http://localhost:8000
```

- **Risk run** (`models/risk.py`): the Stage 5 model for every ward for one local (IST) day,
  saved as a row in `risk_runs` plus one `ward_risk` row per ward. `forecast` mode uses the
  Stage 4 corrected forecast for the day (IMD for earlier days where published, else the
  forecast); `observed` mode is a hindcast from IMD. Every run is marked TEST unless
  `--live` is given in forecast mode. Severity: green below 0.25, yellow from 0.25, orange
  from 0.5, red from 0.75 (Stage 13 sends alerts from orange).
- **API** (`api/main.py`, docs at `/docs`): `GET /v1/risk?lat=&lon=`, `GET /v1/wards/{id}/risk`,
  `GET /v1/wards` (GeoJSON for the map), `GET /v1/runs`, `GET /v1/health`. Without `run_id`
  the newest run valid now is used. Every answer carries the data age and the on-screen
  warnings: TEST data, out of date, stale data (newest input over 3 hours old), wards at
  orange or red, the flood model caveat (when any ward is above green), and the wards at low
  trust (Stage 11).
- **Map** (`web/`, React + MapLibre): wards coloured by severity, a red banner when any ward is
  orange or red, data age (red when stale), a run picker, and a click anywhere for that
  place's ward and risk. `?run=<run_id>` opens a given run. For development run
  `npm run dev` in `web/` (port 5173; set `API_URL` if the API is not on port 8000).

## Replay mode (Stage 7)

```bash
python -m models.replay --fetch 2024-05 2024-10    # archived forecasts, one request per month
python -m models.replay --fetch 2025-05 2025-10    # (Open-Meteo rate-limits: wait if you get 429)
python -m models.replay --report docs/replay.md    # replay 5 flood days, save TEST runs, lead time
```

- **Forecast replays** (8 Jul 2024, 26 May 2025, 19 Aug 2025): each flood day is re-run as if
  issued 0 to 3 days before 00:00 IST, using for every hour only an archived forecast made at
  least that far ahead (Open-Meteo Previous Runs archive, from 2024) and IMD rain only once it
  would have been published.
- **Observed replays** (26 Jul 2005, 18 Jul 2021): no forecasts made days ahead are archived for
  those years, so they use observed IMD rain and measure no lead time.
- Every replay is saved as a TEST run (`replay-YYYYMMDD-leadNd`, `replay-YYYYMMDD-observed`);
  open one on the map with `/?run=<run id>`. Results and limits: `docs/replay.md`.
- **Result:** the model warned all 16 reported ward-days 3 days ahead, but replayed 3 days ahead
  it also warns on 66% of monsoon days. The heavy-rain rule caught 10 of 16 at 3 days while
  warning on 10% of days.

## Heat stress (Stage 9)

```bash
python -m pipelines.run --start 2024-01-31 --end 2025-12-31 --sources openmeteo  # full years
python -m models.heat --fetch 1991 2025          # ERA5 through Open-Meteo, no account needed
python -m models.heat --train 2024-02-01 2024-07-31 --validate 2024-08-01 2024-12-31 \
    --test 2025-01-01 2025-12-31 --report docs/heat.md
python -m models.heat --date today               # heat level per ward -> PostGIS (TEST)
python -m models.heat --date 2025-10-23 --source era5   # a past hot day from ERA5 (TEST)
```

- **Index:** apparent temperature (Steadman, shade), from temperature, humidity and wind; the
  daily maximum over the IST day.
- **Levels:** yellow, orange and red from the 90th, 95th and 99th percentiles of ERA5 1991-2020
  over Mumbai (36.9, 37.8 and 39.4 °C). Stage 13 sends alerts from orange.
- **Forecast:** ECMWF, GFS and ICON, quantile-mapped to ERA5; the way to combine them is chosen
  on August-December 2024 and scored once on 2025. Results and limits: `docs/heat.md`.
- **Map:** the Flood / Heat switch (or `/?hazard=heat`) shows the heat level and the "feels
  like" maximum per ward. The API takes `hazard=heat` on `/v1/wards`, `/v1/risk`,
  `/v1/wards/{id}/risk` and `/v1/runs`; flood stays the default.
- **City scale:** ERA5 has two land cells over Mumbai, so wards differ little. Ward-level heat
  needs land-surface temperature (later stage).

## Landslide susceptibility (Stage 10)

```bash
python -m models.landslide --fetch                       # catalog, DEM, land cover, OSM lines
python -m models.landslide --report docs/landslide.md    # 1 km cells, spatial split, final model
```

- **Area:** a box around the Mumbai Metropolitan Region and Raigad (72.75-73.85 E,
  17.80-19.80 N), 0.01 degree cells, about 18,600 on land.
- **Inventory:** NASA Global Landslide Catalog (news-based, 2007-2017), events located to 1 km
  or better: 25 landslide cells. The GSI inventory needs a Bhukosh login: put its export
  (GeoJSON, GeoPackage or shapefile) in `data/raw/gsi/` and rerun `--report`.
- **Models:** XGBoost and random forest against slope alone, scored on held-out 0.25 degree
  blocks (PR-AUC, and recall in the top 10% / 20% of each held-out area's land).
- **Result:** the final model (terrain, rivers and monsoon rain) puts 14 of 25 held-out
  landslide cells in the top 10% of land. Land cover and road distance score higher but learn
  where landslides get reported, so they are left out. Details and limits:
  `docs/landslide.md`. Saved: `data/processed/models/landslide_xgb.json` and the map
  `data/processed/landslide/susceptibility.tif`. On the map as landslide risk from Stage 15.

## Blending and bust detection (Stage 11)

```bash
python -m pipelines.run --start 2022-05-31 --end 2022-09-30 --sources imd   # and 2023
python -m models.blend --fetch 2021 2025           # archived forecasts, June-September, by month
python -m models.blend --report docs/blend.md      # fit, score, reliability plot, saved model
```

- **Archive:** Open-Meteo's stitched short-lead forecasts (about a day ahead) from GFS and JMA
  (2021), UKMO (2022), ECMWF, ICON and GEM (2023), scored against IMD for June-September
  2021-2025.
- **Blend:** each model quantile-mapped to IMD, then weighted by skill. **Probability** of
  moderate and heavy rain from a logistic regression; the reliability plot is
  `docs/blend_reliability.svg`.
- **Trust:** high, medium or low from the spread of the corrected models. **Bust:** forecast and
  IMD two or more rain classes apart. Scored leaving one monsoon out at a time, plus a forward
  check on 2025.
- **Result:** low trust busts more often (4.7% of cell-days against 2.8% at high trust), but the
  ranges overlap and the 2025 forward check shows little difference. For heavy-rain forecasts the
  gap is clearer: 4% bust at high trust, 9% at medium, 17% at low. The blend's rain amount is no
  better than Stage 4's, so flood risk keeps Stage 4's amount. Spread does not grade heat
  forecasts, so heat keeps a fixed trust. Details and limits: `docs/blend.md`.
- **In the runs:** every flood risk run sets each ward's trust from the forecast windows it used
  (observed rain is high trust), and the API names low-trust wards. Live forecasts now fetch all
  six models; Stages 4 and 9 still use ECMWF, GFS and ICON. Saved model:
  `data/processed/models/blend.json`.

## Vulnerability and routes (Stage 12)

```bash
python -m models.impact --fetch                              # population, facilities, roads
python -m models.impact --build --report docs/impact.md      # vulnerability per ward -> PostGIS
python -m models.impact --routes RUN_ID                      # routes avoiding a run's risky roads
```

- **Population:** Meta/CIESIN High Resolution Settlement Layer, about 30 m cells: 13.2 million
  people in the 24 wards (Census 2011: 12.4 million).
- **Facilities:** OpenStreetMap hospitals (specialist clinics and labs left out) and shelter
  candidates: schools, community centres and assembly points. BMC opens municipal schools as
  flood shelters but its list is not open data; put an official list (CSV: name, lat, lon) in
  `data/raw/shelters/` and it replaces the candidates.
- **Roads:** the OSMnx drive network of the wards plus 1 km (33,000 junctions). Road distance
  from every populated cell to the nearest shelter candidate and hospital.
- **Vulnerability index:** mean rank among the 24 wards of density, share of people on low-lying
  land, and road distance to a shelter and to a hospital (0 to 1, relative).
- **Impact:** people at risk = probability x people exposed (flood: people on low-lying land;
  heat: everyone; landslide: people on or below hillsides, Stage 15); impact score = people at
  risk x (0.5 + vulnerability index).
- **Routes:** in a flood run, segments in orange or red wards that are low-lying or within
  250 m of a reported waterlogging spot are avoided; in a landslide run (Stage 15), segments on
  or below a hillside. Each ward gets a route from its
  population-weighted centre to the nearest reachable shelter candidate and hospital, or
  "no safe route". `models.risk` computes routes for each new flood run; other runs fall back to
  the baseline routes (nothing avoided) with a warning.
- **API and map:** `GET /v1/impact`, `GET /v1/wards/{id}/impact` (with route GeoJSON),
  `GET /v1/facilities`; `/v1/wards` carries population and people at risk. The map lists people
  at risk per ward, shows facilities when zoomed in, and draws the picked ward's routes (dashed
  red when there is no safe route). Results and limits: `docs/impact.md`.

## Alert engine (Stage 13)

```bash
python -m alerts.keys --new                       # Ed25519 signing key in secrets/ (not committed)
python -m alerts.operators --add NAME             # operator: password + authenticator app (TOTP)
python -m alerts.engine --targets --report docs/alerts.md   # false-alarm share per ward
python -m alerts.engine --run latest --hazard flood         # after each risk run
python -m alerts.engine --pending                 # drafts waiting for an operator
python -m alerts.engine --approve ID --operator NAME        # asks for password and code
python -m alerts.engine --cancel ALERT_ID --operator NAME --reason "false alarm"
python -m alerts.engine --cap ALERT_ID            # CAP 1.2 XML
```

- **Rules:** a ward at orange or red gets an alert (action code per hazard and level), expiring
  at the end of the risk window. The next run sends an update when the level, trust or window
  changes, and a cancel when the ward drops below orange. Orange goes out at once; red, any
  lowering or ending of a red alert, a new low-trust alert and a new alert in a ward over its
  false-alarm target wait for an operator. Landslide susceptibility sends no alerts.
- **Messages:** JSON in the shared `Alert` schema (1.3): `alert_id`, `sequence` (1, 2, ... per
  alert, so receivers drop old or replayed messages), `message_type` (alert, update, cancel),
  expiry, `key_id` and an Ed25519 signature over the canonical JSON. TEST unless the run is live
  and `ALERTS_LIVE=1`. The private key is read only by the engine, never by the API.
- **Operators:** two-factor login (scrypt password and a one-time TOTP code, RFC 6238); a code
  works once; five failures lock the operator for 15 minutes.
- **CAP 1.2:** Alert, Update or Cancel with references to earlier messages, ward polygon and
  geocode, signature as parameters; checked against the OASIS CAP 1.2 schema.
- **False-alarm target:** at most 50% of a ward's flood alerts unconfirmed by a flood report
  (`--set-target` per ward). On the 2024-2025 day-ahead replays all 24 wards are over it, so new
  flood alerts wait for an operator. Results and limits: `docs/alerts.md`.
- **API:** `GET /v1/alerts` (in force now or `?at=`), `GET /v1/alerts/{id}` (all messages),
  `GET /v1/alerts/{id}/cap`, `GET /v1/alert-keys`.

## Official alerts (Stage 14)

```bash
python -m pipelines.sources.sachet            # poll SACHET (NDMA); cron every 15 minutes
python -m pipelines.sources.sachet --list     # official alerts stored, newest first
```

- **Source:** SACHET, NDMA's CAP platform: IMD, Maharashtra SDMA, CWC, INCOIS. The Maharashtra
  feed (all items) and the all-India feed (national agencies and items naming Mumbai or its
  neighbours). Feeds keep only the newest 10 and 100 items, so history starts at the first poll.
- **Wards:** those with 5% or more of their area inside an alert's polygons; without a shape,
  LGD district codes 482 (Mumbai) and 483 (Mumbai Suburban). Updates and cancels replace the
  messages they reference.
- **API:** `GET /v1/official-alerts?at=&ward_id=`: in force for the 24 wards, the newest from
  Maharashtra, and the time of the last poll. `/v1/alerts` also counts drafts waiting.
- **Dashboard:** official and HazardLens alerts side by side, wards under an official alert
  outlined in dashed blue, the latest Maharashtra messages, English and Marathi headlines as
  published. Details and limits: `docs/official.md`.

## Landslide risk, model versions, Semester 2 wrap-up (Stage 15)

```bash
python -m models.landslide_risk --fetch                    # IMD years of the landslide catalogue
python -m models.landslide_risk --thresholds --report docs/landslide_risk.md
python -m models.landslide_risk --date today               # today's run (TEST unless --live)
python -m models.landslide_risk --date 2021-07-18 --rain observed   # a hindcast, with routes
python -m models.registry --list                           # every model version and its scores
mlflow ui --backend-store-uri sqlite:///data/mlflow/mlflow.db       # browse them
```

- **Landslide risk per ward** = Stage 10 susceptibility x three-day rain. The rain levels are
  the amounts that half, a quarter and a tenth of 48 rain-triggered landslides in the catalogue
  (2009-2017) came with: 124, 222 and 313 mm give yellow, orange and red in wards of high
  susceptibility, one level lower in moderate wards and two in low ones. Those amounts fall on
  16.5%, 5.6% and 1.8% of June-September windows, so the signal is real but weak. The two
  deadly Mumbai landslide days outside the catalogue, 26 July 2005 and 18 July 2021, come out
  red. Details and limits: `docs/landslide_risk.md`.
- **Impact and routes for every hazard:** landslide impact counts the people on or below
  hillsides (about 289,000; slope of 15 degrees or more on the DEM smoothed over 150 m, so
  towers do not count), and a landslide run with orange or red wards gets routes that keep off
  roads on or below hillsides there. Heat impact counts everyone; heat routes avoid nothing.
- **Map:** a third hazard button, Landslide, with three-day rain per ward, people near
  hillsides and the routes. No landslide alerts: the Stage 13 engine sends flood and heat only.
- **Model versions (MLflow):** every training command registers its model as a new version
  when the files change, with its settings, held-out scores and report; the alias `current`
  marks the version in use, and every risk run names it (for example `flood_xgb v1`). Local
  store in `data/mlflow/`, nothing sent anywhere. `--sync` registers files trained before.
- **Semester 2 report:** `docs/report_sem2.md`.

## Alert templates, voice and picture cards (Stage 16)

```bash
python -m alerts.render --check                         # templates complete? reviewed?
python -m alerts.render --samples --audio               # every kind of message, 3 languages
python -m alerts.render --alert ALERT_ID --audio        # one sent alert -> data/alerts/rendered/
python -m alerts.render --sheet mr --out docs/review/mr.md       # sheet for a native speaker
python -m alerts.render --sign-off mr --reviewer "NAME"          # after their changes are in
python -m alerts.engine --run RUN_ID --hazard heat --at 2025-10-22T18:00+05:30   # a hindcast
```

- **Templates** (`alerts/templates/`): English (the source), Hindi and Marathi, with the same
  keys, plus ward names in Devanagari and the best-known area of each ward. The signed alert
  carries only an action code; `alerts/render.py` turns it into a headline, validity,
  instruction, notes and a separate spoken text with numbers in words.
- **Review:** a sign-off records the reviewer and a SHA-256 of the language's templates; any
  later edit undoes it. TEST alerts render in all three languages, marked "not yet checked";
  live alerts only in English and signed-off languages. **Hindi and Marathi are drafts: not
  reviewed yet** (sheets in `docs/review/`).
- **Voice:** Meta MMS-TTS (`facebook/mms-tts-eng`, `-hin`, `-mar`) on the CPU, downloaded once
  (about 435 MB) into `data/hf/`, offline afterwards; licence CC BY-NC 4.0. About 9 s to make
  35 s of audio; cached in `data/alerts/audio/`. `start.sh` installs the CPU-only PyTorch.
- **Picture cards** (`alerts/card.py`): a portrait SVG per message and language: the level
  written and coloured, a hazard picture, action pictures with captions, the instruction,
  emergency numbers, TEST watermark.
- **CAP:** one `<info>` per language (en-IN, hi-IN, mr-IN); checked against the OASIS schema.
- **API and map:** `GET /v1/alerts/{id}/text?lang=`, `/card.svg?lang=`, `/audio.wav?lang=`,
  `GET /v1/languages`; the alerts list on the map has an English / हिन्दी / मराठी switch
  (`?lang=mr`) with the text, an audio player and the picture card.
- Details, the Whisper listening check and limits: `docs/templates.md`.

## Assistant (Stage 17)

```bash
docker compose up -d --build db redis           # the database image now includes pgvector
python -m assistant.retrieve --build            # official guidance -> pgvector (470 MB model, once)
python -m assistant.answer "कल कुर्ला में जलभराव होगा क्या?"     # ask from the command line
python -m assistant.eval --set test --report data/demo/assistant_test.md
```

- **Ask** in English, Hindi or Marathi on the map (Ask box) or at `GET /v1/ask?q=&lang=` /
  `POST /v1/ask`. The assistant recognises the place (ward ids, 24 area names and 185 locality
  names, Marathi case endings included), the hazard, the day and what is asked.
- **Risk, shelter and alert answers** are fixed sentences in `assistant/templates/` filled with
  what the API returns for that ward. **No language model writes any answer.**
- **Advice** quotes official guidance word for word, with publisher, page and link: 234
  passages from IMD, NDMA and NCDC in `assistant/guidance/`, searched in pgvector with
  multilingual-e5-small embeddings, re-ranked by shared words. Hindi and Marathi passages
  were typed from page images (the PDFs' text is garbled) and need checking.
- **Evaluation:** test set frozen before the code, first run 57 of 60 (en 19, hi 20, mr 18);
  second set written before the fixes, 29 of 30. Heatstroke first aid is the weak spot.
- **Permission:** NDMA asks to be emailed before its text is reproduced; keep the repository
  private until it agrees (draft email in `docs/assistant.md`).
- Details and limits: `docs/assistant.md`.

## Delivery (Stage 18)

```bash
python -m delivery.keys --new                       # VAPID and contact keys, CONTACT_PEPPER in .env
python -m delivery.subscribers --add-sms +919876543210 --wards K-W --lang mr --consent
python -m delivery.send                             # every message in force, to every channel
python -m delivery.send --report                    # the delivery log by channel
```

- **Channels:**
  - CAP feed: each message as a CAP 1.2 file, listed at `/v1/feed/cap.atom`.
  - Web push: encrypted, VAPID-signed, shown by `web/public/sw.js`. On the map, "Alerts in
    this browser" subscribes for a ward.
  - Simulated SMS gateway: 3-segment texts, Unicode for Hindi and Marathi, number masked in
    `data/delivery/sms_outbox.jsonl`.
  - Telegram waits for `TELEGRAM_BOT_TOKEN`.
- **Rules:** once per subscriber and channel, in sequence order, retried up to 3 times, never
  after expiry, at most 10 an hour per subscriber (cancels always go), in the subscriber's
  language.
- **Privacy:** phone numbers and push addresses are stored sealed; the API can store them but
  not read them. Consent is recorded, and contacts are wiped after 90 days (`--purge`). Push
  goes only to known browser push services.
- **Checked:** one alert reaches three channels and is logged (demo step `delivery`); web push
  also checked in a real Chrome through Google's push service.
- Details and limits: `docs/delivery.md`.

## Citizen reports (Stage 19)

```bash
python -m reports.review --pending                  # reports waiting for a person, best first
python -m reports.review --validate ID --operator NAME   # password and authenticator code
python -m reports.review --labels                   # validated reports as flood labels
```

- **On the map,** "Report what you see": "Flooding here" with the water level (ankle, knee,
  waist, above), an optional photo and note, or "No flooding here", at the phone's position or
  the clicked point. In English, Hindi or Marathi. API: `POST /v1/reports`, `GET /v1/reports`.
- **Checks:**
  - inside the 24 wards, in the last 48 hours;
  - 5 reports an hour and 20 a day per device;
  - photos at most 5 MB, JPEG, PNG or WebP by content, at most 40 megapixels.
- **Photos** are re-encoded from their pixels, so GPS position, camera and every other metadata
  block are gone. They are never served publicly and are deleted after 90 days.
- **Score** (0 to 1): agreement with the flood run, with neighbours' reports, with known
  flooding places, the evidence given, and how soon it was sent. Each report keeps its reasons.
- **Labels only by review:** a report becomes a label only when an operator validates it.
- Details and limits: `docs/reports.md`.

## Feedback loop (Stage 20)

```bash
python -m feedback.cycle --run --report docs/feedback/cycle-DATE.md   # compare, drift, retrain
python -m feedback.cycle --promote CYCLE_ID --operator NAME          # only if the rule passed
```

- **A cycle:**
  - turns validated citizen reports into labels;
  - compares the flood model with them;
  - measures drift of the latest monsoon's inputs (PSI) and of how often the model warns;
  - retrains a candidate;
  - decides by a fixed rule: at least as many held-out floods caught, a Brier score lower by
    0.002, no more than 5% more warnings.
- **Nothing changes in use** until an operator promotes the candidate, with password and
  authenticator code. It then becomes the new `current` version in MLflow.
- **First cycle** (`docs/feedback/cycle-20261123-1629.md`): no validated reports yet, so no
  change. 2025 rain inputs a little drier than earlier years (PSI 0.13-0.16). The model flags
  43-60% of monsoon ward-days, which validated "no flooding here" reports could bring down.
- Details and limits: `docs/feedback.md`.

## Offline relay simulation (Stage 21)

```bash
python -m relay.coverage --figures docs/relay --report data/relay/coverage.md   # 320 settings
python -m relay.attack --black-holes --report data/relay/attack.md             # attack test
```

- **The scene:** a 500 m patch with the network down; phones near its edge get the alert, and
  app users pass it on phone to phone.
- **Varied:** people 5 to 40 m apart, 5 to 40% with the app, 10/25/50/100 m range, hop
  limits 2 to unlimited.
- **Coverage graphs** in `docs/relay/`. The relay is all or nothing: it reaches almost every
  app user once each has a few others in range (for example 10% adoption, people 10 m apart,
  50 m range), and stays with the edge phones below that.
- **Attack test**, with real Ed25519 signatures:
  - 0 of 405 fake packets accepted (forged, altered, signed by another key, expired,
    malformed);
  - no old or repeated message accepted, even with the hop count reset;
  - no phone sent more than its cap;
  - the real update still reached every honest phone with half the phones dropping
    everything.
- Details and limits (a simulation, not radio): `docs/relay.md`.

## Operator console (Stage 22)

```bash
python -m alerts.operators --add NAME             # once: password and authenticator secret
python -m console                                 # http://127.0.0.1:8020, this machine only
python -m console --at 2025-08-19T07:00+05:30     # a drill, acting as at that time
```

- **Where it runs:** beside the alert engine, with the signing key. The public API still never
  signs.
- **Login:** a password and an authenticator code. Approving or cancelling needs both factors
  in the last 5 minutes, or a fresh code. Every action, refused ones too, is logged.
- **Waiting for approval:** the held drafts and why they wait (red, low trust, ward over its
  false-alarm target). Approve or reject them one at a time or in a batch.
- **Active alerts:** each with its reach (subscribers who could get it, how many each
  channel reached, the CAP feed, the ward's population) and a Cancel button that asks for a
  reason. After a send, delivery runs at once.
- **False alarms:** the unconfirmed share per ward against its target, and each recent
  alert's outcome (confirmed by a validated report, cancelled by an operator, not seen, no
  reports).
- **Demo step `console`:** a drill on 19 Aug 2025. It logs in, approves the red K-W draft
  (reach 1 of 1 plus the CAP feed), then cancels it as a false alarm.
- Details and limits: `docs/console.md`.

## End-to-end run and final report (Stage 23)

```bash
python -m scripts.e2e --report docs/e2e.md     # about 3.5 minutes; also the demo step e2e
```

One run takes a TEST hindcast of 19 Aug 2025 (a real flood day) through every stage:
1. the day-ahead forecast and the alert rules;
2. an operator approving F/North on the console;
3. delivery as an SMS in Marathi, a web push in Hindi (received and decrypted) and the CAP
   feed;
4. picture cards and Marathi speech;
5. three citizen reports, validated by the operator;
6. a feedback cycle and a model update.

**The model update** runs in a sandbox copy (`data/e2e/sandbox/`), so TEST labels never
train the real model. The rule's verdict is recorded as it is; then the candidate is promoted
as a labelled drill, and the forecast is run again with it.

**Timings:** each step is timed. Forecast to phone takes about 1.3 s of computing;
retraining takes about 3 minutes. Public API calls take 10 to 50 ms.

**Documents:**
- `docs/e2e.md`: the run;
- `docs/report_final.md`: the Semester 3 and final report, including the security
  checklist;
- `docs/poster/poster.pdf`: an A1 poster, made from `poster.html`; team names, guide and institution
  are in its header (filled in 2026-12-09).

## Region packs and the H3 grid (Stage 26)

```bash
python -m regions.build --region mumbai                # cells, admin units, shares, elevation
python -m regions.build --region uttarakhand_alaknanda # Chamoli + Rudraprayag (68 MB DEM, once)
python -m regions.build --list
```

- **Packs:** `regions/<name>/region.yaml` gives a region's bbox, hazards, languages, sources
  and admin layers. Two so far: `mumbai` (the 24 wards) and `uttarakhand_alaknanda`.
- **Cells:** H3 res 8 (about 0.74 km²) and res 7 (about 5.2 km²) in PostGIS (`cells`), with the
  share of each cell in each ward or district (`cell_admin`), Census 2011 district codes and
  elevation and slope statistics. Mumbai: 789 res-8 cells; Uttarakhand: 12,751.
- **Nothing changes for Mumbai users:** wards stay, as an admin layer mapped onto the cells.
- **Limits:** LGD codes are not verified (the LGD site needs a captcha); district polygons are
  Census 2011 shapes. Details: `docs/regions.md`.

## Terrain, OpenStreetMap and population per cell (Stage 27b)

```bash
python -m pipelines.ingest --region mumbai --source all   # copdem, terrain, osm, worldpop
python -m pipelines.ingest --check                        # cells, missing HAND, hospitals, schools, people
```

- **HAND** (height above nearest drainage) from Copernicus GLO-30 with pysheds, per cell
  (mean, min, 10th percentile) plus slope; rasters in `data/processed/terrain/<pack>/`.
- **OpenStreetMap** from Geofabrik zone extracts clipped with pyosmium: `osm_roads`,
  `osm_pois` (hospitals, schools, community halls, shelters, assembly points), `osm_water`.
- **Population** per cell from WorldPop 2025 constrained, 100 m.
- **Catalogue:** every download is listed with its SHA-256 in the committed `catalog.yaml`;
  `docs/data_log.md` gets a generated table from it.
- **Population source per pack:** WorldPop constrained counted only 4.07 M people in Mumbai's
  wards, so Mumbai uses HRSL (13.2 M) since Stage 27a. Details: `docs/terrain.md`.

## Weather and river data per query cell (Stage 27a)

```bash
python -m pipelines.ingest --region mumbai --source era5 --start 2024-06-01 --end 2024-09-30
python -m pipelines.ingest --region mumbai --source imd --start 2000-01-01 --end 2025-12-31
python -m pipelines.ingest --region mumbai --source single_runs --start 2024-07-29 --end 2024-07-30
```

- **Query cells:** dated data is fetched once per H3 res-5 cell (6 in Mumbai, 57 in
  Uttarakhand); res-7/8 cells read it through `cells.query_cell` and `cell_weather_hourly`.
- **Held:** ERA5 hourly June-September 2015-2025 (more months for Mumbai and early
  Uttarakhand years, see `docs/weather.md`), IMD daily 2000-2025, Single Runs for two
  July 2024 runs (they reach back only to May 2024). No account needed for any of them.
- **GloFAS:** blocked until `EWDS_API_KEY` is in `.env`; built and tested on a fixture.
- Details and limits: `docs/weather.md`.

## Event labels database (Stage 28)

```bash
python -m pipelines.events --region uttarakhand_alaknanda   # rebuild a pack's events
python -m pipelines.events --list                           # counts per pack, source, hazard
```

- **One table** `events` for both packs: Mumbai's ward flood table, NASA landslide catalog,
  validated citizen reports (never TEST) and a hand-kept list of 8 major Chamoli and
  Rudraprayag events (`labels/hill_events.csv`, each with a source page that was opened).
- **Cells:** events within 5 km link to res-8 cells; coarser ones only to their res-5 query cell.
- **Labels:** `cell_day_labels` gives 1 or 0 per cell, day and hazard; no row means unknown.
- **Blocked:** GSI's landslide inventory needs a manual export. Details: `docs/events.md`.

## Time machine per cell (Stage 29a)

```bash
python -m replay --region mumbai --at 2025-08-19T00:00+05:30        # one replay (TEST)
python -m replay --events --report docs/replay_cells.md             # every labelled event
```

- **As of a past moment:** rain observed up to that time, then the latest forecast run issued
  at least 6 hours before it. Older years run with observed rain as a perfect forecast.
- **Separate database** `hazardlens_replay`: risk per res-8 cell (`cell_risk`); live tables are
  only read. Every replay is TEST and none creates or sends an alert.
- **Baseline rule:** IMD rain classes with HAND for floods, three-day rain with slope for
  landslides: the yardstick for Stage 30.
- **Synthetic scenarios:** a real event's rain scaled or shifted, always marked.
- **Five regions (Stage 29b):** Mumbai and Uttarakhand, plus event packs for Wayanad, Sikkim
  and Kullu + Mandi. Events older than the forecast archive replay with observed rain, on the
  day only, and only where the rain record is complete; the rest are listed as skipped.
- **First result:** of 30 event days replayed, 2 reached orange on their own cells (Mumbai 2017
  and 2020, both city-wide). For Wayanad 2024 the rain inputs were far under the gauges
  (ERA5 57 mm a day against IMD's 222 mm); Sikkim 2023 was a lake burst, not rain, so a rain
  rule cannot see it. Details: `docs/replay_cells.md`.

## Evaluation harness and model cards (Stage 30)

```bash
python -m evaluation --card all --register     # score every method, write docs/model_cards/
```

- **Frozen test set** (`evaluation/testset.yaml`): test 2015-2025, 79 labelled disaster days
  (15 flood, 64 landslide), fingerprinted before any score was computed; scoring refuses to run
  if the labels behind it change.
- **One way to score** the Stage 29 rule (on IMD and on ERA5 rain), the heavy-rain rule, slope
  only and Mumbai's ward models v1: hits on the disaster's own cells, how much of the pack was
  warned to get them, how often each warns over a season, lead time from the forecast replays.
- **Findings:** for Mumbai floods the rain input decides (IMD 6 of 7 days, ERA5 2 of 7, same
  rule), but hits come with wide warnings; for hill landslides the Maharashtra rain levels do
  not transfer (median three-day rain on landslide days 25-81 mm against a 124 mm yellow).
- Cards: `docs/model_cards/` (scoreboard.json holds what Stages 31-32 must beat).

## Nepal pack, recent landslides and NASA rain (Stage 30b)

```bash
python -m regions.build --region nepal_bagmati                 # 8 districts around Kathmandu
python -m pipelines.ingest --region nepal_bagmati --source all  # DEM, HAND, OSM, WorldPop Nepal
python -m pipelines.events --region nepal_bagmati              # BIPAD labels (fetched once)
python -m pipelines.ingest --region nepal_bagmati --source imerg --start ... --end ...  # needs Earthdata
```

- **Nepal: Bagmati hills**, the first pack outside India: Rasuwa, Sindhupalchok, Nuwakot,
  Dhading, Kathmandu, Lalitpur, Bhaktapur, Kavrepalanchok (9,160 km2, 4.3 million people).
  Research and replay only; its area page names DHM and NDRRMA as the official warners.
- **Recent landslides:** Nepal's government portal BIPAD gives 1,324 landslides and 441
  floods in these districts from 2011 to 2026, including 28 Sep 2024 (106 landslides in a day),
  the Melamchi flood (Jun 2021) and the Rasuwagadhi flood (Jul 2025). India's catalogue labels
  stop in 2017; these are the first recent labels in numbers.
- **NASA IMERG** satellite rain (10 km, worldwide) has an adapter, tested offline, and is
  **blocked** until an Earthdata login is in `.env` (NEEDS_FROM_ME item 14). Nepal has no IMD,
  so its rain is ERA5 (monsoons 2015-2025) meanwhile.
- The test set was refrozen on purpose (reason logged in `evaluation/testset.yaml`); the rule
  is `baseline_rule v2`. On Nepal's test days the ERA5 rule catches 15 of 337 landslide days
  and 8 of 123 flood days; slope alone catches 304 of 337 by warning every day.

## Mumbai flood model v2 (Stage 31)

```bash
python -m models.flood_v2 --train                   # fit on June-September 2005-2014 only
python -m evaluation --card all --register          # scores it on the frozen test set
```

- **More flood days to learn from:** news was searched around the very heavy rain days of
  2000-2014; 26 flood days were found for 2005-2014 (`labels/mumbai_flood_search.csv`, with
  33 place rows added to `labels/flood_events.csv`). All are before 2015, so the frozen test
  set did not change. Most dates come from search summaries and none are reviewed.
- **Model:** the chance that flooding is reported, from IMD rain of the day, the two days
  before and the tide (logistic regression, coefficients kept at zero or above), applied per
  query cell; only cells whose HAND p10 is 1 m or less are warned.
- **On Mumbai's 7 test flood days:** catches 7 (IMD rule 6, flood v1 7), warns 58% of the
  city on those days (rule 63%), and warns on 10.4% of season days (rule 7.3%, v1 62.4%).
  The price of the HAND cut: 55% of flooded ward cell-days at orange against the rule's 66%.
  Card: `docs/model_cards/flood_v2.md`. Registered as a candidate (`flood_v2 v2`); the live
  engine still runs flood v1 until a promotion with password and TOTP.

## Landslide model v2 for the hills (Stage 32a)

```bash
python -m models.landslide_v2 --train               # normals 2000-2014, labels 2007-2014
python -m evaluation --card all --register          # each pack scored by the model that never saw it
```

- **Idea:** Stage 30 showed that rain levels fitted on Maharashtra miss Himalayan landslides,
  so rain is measured against each query cell's own June-September normal (three-day rain over
  its 99th percentile, fifteen-day rain over its mean), and one model serves every pack.
  Nepal's ERA5 was filled in for June-September 2011-2014 so its BIPAD landslides could train.
- **Region holdout:** six models, each fitted without one pack; that pack is scored by it.
- **Result, honestly negative:** 291 of 375 hill test landslide days caught (the Stage 29 rule
  16), but with warnings on 84-99% of season days, close to slope-only (100%); it ranks
  landslide days better than the rule in only 2 of 5 hill packs. Already on the dev years,
  catching 80% of landslide cell-days meant orange on 65% of cell-days: daily rain at 25 km,
  against these catalogues, separates landslide days only weakly. Kept as fitted, not retuned.
  Card: `docs/model_cards/landslide_v2.md`. The GSI susceptibility zonation that should
  replace the slope step is still blocked (NEEDS_FROM_ME item 3).

## Upstream countdown (Stage 32b)

```bash
python -m pipelines.ingest --region sikkim --source himag      # Hi-MAG glacial lakes (58.7 MB zip, once)
python -m models.upstream --pack sikkim --lakes                # who lives below each lake of 0.1 km2+
python -m models.upstream --pack sikkim --lake GL088195E27912N --at "2023-10-03 22:13" --places
python -m evaluation.upstream                                  # the card for four past floods
```

- **What it is:** Kedarnath 2013, Melamchi 2021, South Lhonak 2023 and Rasuwagadhi 2025 stayed
  green under every rain rule, because their water came from upstream. HazardLens cannot see a
  lake burst. Once a burst is known, the countdown gives every place below it an earliest and
  latest arrival: the D8 river path on the 30 m terrain, at a fixed 10 to 2.5 m/s, and a corridor
  within 1 km of the river and up to 20 m above it. Output is TEST; nothing reaches the alert
  engine.
- **Lakes:** Hi-MAG, 2008-2017, CC BY 4.0 (459 in Sikkim, 140 in Nepal Bagmati, 77 in
  Uttarakhand, 63 in Kullu + Mandi).
- **Result:** in the one timed check, Chungthang 2023, the reported 00:30 fell inside the window
  (00:10 to 06:04). Kedarnath town gets minutes; Chungthang and Bhumlu about two hours at
  worst. Rasuwagadhi's labelled points are ward centres 7-9 km from the river, so 0 of 8 fall in
  its corridor. Card: `docs/model_cards/upstream_countdown.md`; topic doc: `docs/upstream.md`.

## Ensemble uncertainty (Stage 33)

```bash
python -m pipelines.sources.ensemble             # DAILY: ECMWF ENS (51) + GEFS (31) members, every pack
python -m models.ensemble --live --pack mumbai   # chance of heavy rain and of orange, latest run (TEST)
python -m models.ensemble --fit --bootstrap      # rain scenarios fitted on 2026 + 50 model refits
python -m evaluation.ensemble                    # score on the 2024-2025 monsoons -> model card
```

- **What it is:** a chance instead of a single answer.
  - **Live part:** stores every member of two real ensembles each day, as IMD-day rain per
    query cell (`forecast_member_days`, migration 005). Open-Meteo keeps no past ensemble runs,
    so collection starts on 2026-12-08 and a missed day is lost.
  - **Past part:** turns the one ECMWF run held for each day into 50 rain scenarios. The
    scenarios use that run's errors in the 2026 monsoon (after the frozen test set) and keep
    the error patterns of real days across cells and leads.
  - **Through the models:** flood v2 and landslide v2 read the scenarios, and refits on
    resampled years add model uncertainty.
- **New sources:** `ensemble` and `imd_rt` (IMD's real-time daily grids, the 2026 truth).
  Single Runs now take `--sample N` query cells per pack: about 9,500 calls instead of 84,000.
- **Result:** on the 2024-2025 monsoons (out of sample), the scenarios beat the single run everywhere.
  - **Mumbai heavy days (64.5 mm):** Brier skill against climatology is 0.27-0.32 at leads
    1-3, where the single run scores about 0.
  - **Rain amount:** CRPS is 25-37% below the single run's error in every pack.
  - **Very heavy days and hill packs:** the scenarios still lose to climatology there, and their
    chances above 0.7 are overconfident.
  - **Levels:** in Nepal a chance of 50% or more catches 28-30 of 60 landslide days (single run
    20-28), at the price of more warned days. Landslide v2 still warns most hill days (Stage 32a).
- Card: `docs/model_cards/ensemble_uncertainty.md`; topic doc: `docs/ensemble.md`.

## Final demo and report (Stage 43, phone drill next)

```bash
python -m scripts.e2e2 --report docs/e2e2.md     # the second plan's chain: cell risk to a call for help
python -m scripts.report_tables --write          # the report's score tables, from the scoreboard
```

- **One run, the whole second plan:** flood v2 per cell on 19 Aug 2025, the South Lhonak
  countdown, a drill alert through the real approval, the region broadcast, two phones deciding
  from their own cells, the offline route and map, check-ins, the SMS fallback after 3 minutes,
  a Marathi reply read as a call for help, the console, and the all-clear. All TEST; no model
  touched; no real phone or number reached (`docs/e2e2.md`).
- **The report:** `docs/report_plan2.md`. Its score tables are generated from
  `docs/model_cards/scoreboard.json`, and a test fails if they drift apart.
- **The viva:** a 10-minute runbook in `docs/demo.md`; the poster (`docs/poster/`) and slides
  (`docs/slides/`) cover both plans.
- **Still to do:** the phone checks of Stages 37-40 in one sitting with both phones; their
  measured times go into the report.

## After an alert: status, SMS fallback, drills (Stage 40, phone drill next)

```bash
python -m delivery.sms_bridge                       # SMS bridge for the gateway phone, 127.0.0.1:8030
python -m delivery.gateway --pair R9ZNC04GP3J       # once: key into the gateway app (after --new-key)
python -m drills run --ward K-W --level red --watch 15   # a TEST drill end to end, report in docs/drills/
```

- **Check-ins (opt-in):** a phone that agrees confirms every alert it shows, and its owner can
  answer "I am safe" or "I need help" from the alarm. Only "need help" carries the phone's cell.
- **SMS fallback:** no confirmation within 3 minutes (red) or 10 (orange), and the optional
  backup number gets the alert by SMS. Updates and cancels follow by SMS.
- **The SMS number is a phone:** a small gateway app on phone B sends queued texts from its SIM
  and hands replies to the PC over USB. Every request is signed; at most 80 texts a day.
- **Replies by SMS** in English, Hindi or Marathi (one typo allowed; "not safe" means help).
  Only people who subscribed get an answer.
- **Console:** check-ins per alert and a list of calls for help. A number is revealed only with a
  fresh authenticator code, and every reveal is logged.
- **Drills:** the drill operator approves through the real approval with its own TOTP secret, and
  can act only on TEST `drill-` alerts. Forecast runs ignore drills.
- **Topic docs:** `docs/status.md`, `docs/drills.md`.

## Offline escape map (Stage 39, blocked on phones for the walk test)

```bash
python -m models.map_pack --all     # signed street map per region (after the OSM ingest), 0.5-3.5 MB
```

- **What it is:** the app shows the way to safety with no network. It draws the streets and the
  route from the phone's cell to a safe place, and guides the person along it.
- **The guidance:** a you-are-here dot from GPS, an arrow turned by the compass, metres and
  minutes left, the next turn, an off-route warning with "route from where I am now", and
  arrival. It opens from the alarm with "Show the way". Nothing is sent anywhere.
- **The map:** built from the OpenStreetMap data already ingested, and signed with the route
  pack key under its own format.
- **The checks:** the guidance matches Python exactly on shared vectors, and the same map scenes
  are drawn to PNG on the PC for checking.
- **Topic doc:** `docs/escape_map.md`.

## Cell targeting that keeps the phone's place private (Stage 38, blocked on Firebase and phones)

- **How it works:** an alert goes to every phone of its region (one Firebase topic per region,
  TEST and live apart). Each phone decides whether the alert is meant for it.
- **Where the phone is:** the app turns the phone's position into an H3 cell, on the phone.
  The signed route pack now maps cells to wards, so the phone knows its own wards. The position
  and the cell never leave the phone, and the server keeps nothing per phone.
- **What rings:** only alerts for the phone's wards ring or notify. A phone that does not know
  where it is acts on every alert of the region. An alert it already shows keeps its updates
  and cancel after a move.
- **Blocked:** on the same Firebase project and phones as Stage 37.
- **Topic doc:** `docs/targeting.md`.

## Alarm pipeline (Stage 37, blocked on Firebase and phones)

- **The alarm:** a red alert rings a full-screen alarm on the HazardLens app, over the lock
  screen and, where the owner allowed it, through silent mode. Orange is a notification, and a
  cancel clears it.
- **How an alert gets there:** the server sends the signed alert exactly as issued through
  Firebase (`POST /v1/devices/register` stores the phone's token, sealed). The app can also pull
  alerts in force from the API.
- **The check:** both paths go through one check on the phone (alert key only, signature,
  expiry, newer sequence, remembered across restarts). That check and the alarm rule match the
  server's Python on shared vectors.
- **Blocked:** a Firebase project (NEEDS_FROM_ME item 6) and the two-phone checklist (item 7).
- **Topic doc:** `docs/alarm.md`.

## MCP server (Stage 42)

```bash
python -m mcp_server     # stdio; add to Claude Code: claude mcp add hazardlens -- <venv python> <repo>/mcp_server
```

- **What it is:** an assistant such as Claude can ask HazardLens questions through 15 read
  tools: regions, the command-center picture, Mumbai risk and alerts, safe places, walking
  routes, glacial lakes, and past-event replays. The tools call the API's own GET routes, so
  the answers match the map.
- **The one write tool:** `run_replay` (`readOnlyHint: false`) runs the time machine into the
  separate replay database.
- **No alert actions:** no tool approves, sends or cancels an alert, nothing imports `alerts`,
  and every answer carries the TEST note.
- **Topic doc:** `docs/mcp.md`.

## Command center (Stage 41)

Open `/?area=sikkim&view=command`, or use the Map / Command center switch in the area bar.

- **What it shows:** a read-only TEST planning picture for every area:
  - people, safe shelters and their capacity, gaps over 2 km, safe hospitals;
  - the share of people within 30 and 60 minutes of a safe shelter, per hazard profile;
  - the routes from any clicked point;
  - the busiest shelters against their capacity;
  - glacial lakes, with a burst's what-if corridor coloured by arrival time;
  - the phones' route pack and the live ensemble.
- **No actions:** nothing on it sends or approves an alert. That stays in the operator console,
  with a password and a second factor.
- **API:** `GET /v1/regions/{name}/command`, `/lakes`, `/lakes/{gl_id}/countdown`, `/cell`.
- **Topic doc:** `docs/command_center.md`.

## Android app skeleton (Stage 36)

```bash
cd android && ./gradlew :core:test :app:assembleDebug   # needs the Android SDK (docs/android.md)
```

- **What it is:** `android/` holds the phone app (`org.hazardlens.app`: Android 8.0 and up,
  Jetpack Compose). It downloads a region's signed route pack, checks it, keeps it offline, and
  shows a cell's routes per hazard profile, under a permanent TEST banner.
- **How the checks are kept identical:** the checks live in a plain Kotlin `core` module:
  - canonical JSON byte-identical to Python's;
  - Ed25519 through BouncyCastle;
  - the route pack and alert checks.

  `core` is tested against vectors that `scripts/android_vectors.py` writes from the Python
  code. They cover a real Mumbai pack slice, tampered, expired and wrong-key packs, and a run of
  alerts. Kotlin and Python must agree on every verdict.
- **CI:** GitHub Actions builds the APK on every push to `android/`.
- **Not yet:** run on a phone (NEEDS_FROM_ME item 7).

  Topic doc: `docs/android.md`.

## Routes and signed route packs (Stage 35)

```bash
python -m models.routing --all              # walking routes per cell and hazard profile
python -m alerts.pack_keys --new            # once: the route pack key (never the alert key)
python -m models.route_pack --all           # signed packs in data/processed/route_packs/
curl "localhost:8010/v1/regions/mumbai/cells/<cell_id>/routes?profile=flood"
```

- **What it is:** every populated res-8 cell gets a walking route by road to its nearest safe
  shelter and nearest safe hospital (Stage 34), for each hazard profile of its pack.
  - **Profiles** (built ahead of time, so a phone needs no connection):
    - `none`;
    - `flood`: avoids road less than 3 m above drainage or in a glacial-lake corridor;
    - `landslide`: avoids road on, or below, 25-degree ground within 100 m.
  - **When no other way exists,** a route crosses flagged road and says how many metres.
  - **Walking time:** Tobler's hiking function on the DEM.
  - **Hills:** where a safe shelter is more than an hour away, the cell also gets a quicker
    route to the nearest least exposed place, never called safe.
- **Packs:** each region is one gzip JSON file, signed with Ed25519.
  - The key is separate from the alert key (`hzp-` key ids, own table `pack_keys`); the code
    refuses the alert key.
  - Packs expire after 30 days.
  - A phone checks the format, the key, the signature, the expiry and the sequence.
  - Read-only API: `/v1/regions/{pack}/route-pack`, `/route-pack/info`,
    `/cells/{cell}/routes`, `/v1/pack-keys`.
- **Result:** Mumbai 93% of people within 30 minutes of a safe shelter (80% when
  avoiding low roads); Wayanad 80%; Nepal Bagmati 76%. In the Himalayan packs almost no one is
  within an hour of a safe shelter, and least exposed places bring 2–21% within an hour. Packs
  are 97 KB (Mumbai) to 2.3 MB (Nepal), because shared stretches of route are stored once.

  Topic doc: `docs/routing.md`.

## Safe places (Stage 34)

```bash
python -m pipelines.ingest --region mumbai --source osm_buildings   # floor area under each candidate
python -m models.safe_places --all                                  # checks, nearest per cell, store
curl "localhost:8010/v1/regions/sikkim/cells/<cell_id>/safe-places" # nearest safe + least exposed
```

- **What it is:** every OSM school, hall, shelter and assembly point in every pack is checked,
  with a reason for every failure:
  - flood: at least 5 m above drainage and outside glacial-lake corridors;
  - landslide: slope under 15 degrees and no 25-degree ground above it within 200 m;
  - reachable: a road within 250 m.

  Capacity is floor area / 3.5 m2 (Sphere). Each res-8 cell gets its 3 nearest safe shelters and
  the nearest safe hospital. Hospitals are listed but not counted as shelters. Where nothing safe
  is within 2 km, the cell gets the 3 least exposed places, labelled "not safe by the rule".
  Read-only API under `/v1/regions/{pack}/safe-places`. Not an official list (NEEDS_FROM_ME
  item 12).
- **Result:**
  - Mumbai: 522 of 920 candidates are safe, with known capacity for about 211,000 people out of
    13.2 million.
  - Wayanad: 712 of 1,070. Nepal Bagmati: 1,882 of 6,853.
  - Himalayan packs: almost nothing passes (Sikkim 1 of 60, Uttarakhand 1 of 43, Kullu + Mandi
    38 of 478), because nearly every place has steep ground above it. The least-exposed tier is
    the practical answer there.

  Topic doc: `docs/safe_places.md`.

## Areas on the map (after Stage 29b)

The map now has an area switch: Mumbai keeps its live ward page, and Uttarakhand, Himachal,
Sikkim and Wayanad each get a page of their past disaster days. Pick a day to see the cells the
Stage 29 rule coloured that morning, how many people were in them, and whether the rule reached
orange where it happened. Every area page is a TEST replay, never a warning. Read-only routes
under `/v1/regions`; details and limits in `docs/areas.md`.

## Layout

```
api/        config, shared schemas (api/schemas.py), database tables, main.py (FastAPI)
pipelines/  raw store, pilot grid, one fetcher per source (sources/sachet.py: official
            alerts), runner, QC checks, fault detector
scripts/    load_wards.py, demo.py (the demo end to end), e2e.py and e2e_report.py
            (forecast to model update in one run, Stage 23)
models/     forecast.py (bias correction and skill scores), tide.py (harmonic tide),
            flood.py (XGBoost flood model), risk.py (risk run for every ward -> PostGIS),
            replay.py (past flood days as if live, lead time), heat.py (heat stress),
            landslide.py (landslide susceptibility, MMR and Raigad), blend.py (model blend,
            trust levels, bust detection), impact.py (population, shelters, hospitals,
            vulnerability, people at risk, routes), landslide_risk.py (landslide risk per
            ward: susceptibility and three-day rain), registry.py (model versions in MLflow)
alerts/     keys.py (Ed25519), operators.py (two-factor login), engine.py (rules, messages,
            false-alarm targets), cap.py (CAP 1.2 export), render.py (text in three languages,
            review sign-off), voice.py (MMS-TTS speech), card.py (picture cards),
            templates/ (en, hi, mr and ward names)
web/        the map (React + MapLibre)
assistant/  understand.py (language, place, hazard, day, intent), answer.py (templates and
            API), retrieve.py (guidance in pgvector), eval.py and eval/ (question sets),
            guidance/ (official passages and sources), templates/, places.toml
delivery/   keys.py (VAPID, contact key), seal.py (sealed contacts), subscribers.py,
            channels.py (CAP feed, web push, simulated SMS), send.py (the delivery service and
            its log), testpush.py (local stand-in for a push service)
reports/    intake.py (checks, rate limits, validation score), photos.py (limits, metadata
            removal), review.py (operator validation, labels)
feedback/   cycle.py (compare, drift, retrain, promotion rule)
relay/      device.py (what a phone accepts and relays), coverage.py (sweep and graphs),
            attack.py (fake, old and repeated packets)
console/    app.py (operator console: login, approve, reject, cancel), auth.py (sessions,
            fresh second factor), views.py (waiting, active, reach, false alarms), static/
regions/    region packs (<name>/region.yaml), build.py (H3 cells, admin shares, elevation),
            boundaries.py (district polygons)
docker/db/  the database image: PostGIS plus pgvector
labels/     flood_events.csv, the hand-kept flood label table
docs/       data_log.md (source, date, licence, citation), qc_report.md, labels.md, forecast_skill.md,
            flood_model.md, replay.md, report_sem1.md (Semester 1 report), heat.md,
            landslide.md, blend.md and blend_reliability.svg, impact.md, alerts.md,
            official.md, landslide_risk.md, report_sem2.md (Semester 2 report), templates.md,
            review/ (sheets for native speakers), assistant.md, delivery.md, reports.md,
            feedback.md and feedback/ (cycle reports), relay.md and relay/ (coverage graphs),
            console.md, e2e.md, report_final.md (final report), poster/ (A1 poster)
data/       raw and processed files, not committed
```

## Rules

- Every module exchanges the Pydantic models in `api/schemas.py`, keyed by `ward_id`
  (`A`, `F-N`, `K-W`, ...). Change a schema only by bumping `SCHEMA_VERSION`.
- Split training data by time, never randomly.
- Every demo alert is marked TEST.
- Secrets live only in `.env`.

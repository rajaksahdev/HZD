# HazardLens: Semester 2 report

Heat, landslides, forecast trust, impact, alert rules and official alerts for Mumbai's 24 wards.
Stages 9 to 15 of the project plan. Written 21 November 2026.

HazardLens is a decision-support prototype. Official warnings come from IMD, NDMA and the
Maharashtra state authorities. Every run and alert the prototype has made is marked TEST.

## Summary

- **Three hazards on one map, each with impact and routes.** Flood, heat and landslide runs
  are written to PostGIS per ward and day. Each counts the people it reaches (flood: people on
  low-lying land; heat: everyone; landslide: people on or below hillsides), weights them by a
  vulnerability index, and gives every ward a road route to the nearest shelter candidate and
  hospital that keeps off the roads the run puts at risk.
- **Heat is the most usable new hazard.** Levels are the 90th, 95th and 99th percentiles of
  ERA5 1991-2020 apparent temperature. The corrected day-ahead forecast is off by 0.9 °C on
  average (2025) but catches only 12 of 49 orange cell-days; repeating yesterday would do
  better, if it were available live. Orange days a year rose from about 18 (1991-1995) to 57
  (2021-2025).
- **Landslides: a weak but real signal.** Susceptibility from terrain and monsoon rain puts 14
  of 25 held-out landslide cells in the top 10% of land. A rain trigger learned from 48
  catalogued landslides (124 / 222 / 313 mm in three days for yellow / orange / red) marks rain
  three to six times as common around landslides as on ordinary monsoon days. Both deadly
  Mumbai landslide days outside the catalogue come out red, but they were also record rain days.
- **Forecast trust is a weak signal for rain, none for heat.** Low trust (the six forecast
  models disagree) busted 4.7% of the time against 2.8% at high trust; for heavy-rain forecasts
  17% against 4%. The heat forecasts' spread does not grade them.
- **Alerts are signed, versioned and held for a person where it matters.** Ed25519 signatures,
  sequence numbers, CAP 1.2 export and two-factor operator approval work end to end. Every
  ward is over its flood false-alarm target, because the Stage 5 flood model still over-warns,
  so every flood alert now waits for an operator.
- **Official alerts are shown beside ours.** SACHET (NDMA) alerts are polled and drawn on the
  map. History starts at the first poll: SACHET keeps no archive, so a ward-by-ward comparison
  needs a monsoon of polling.
- **Every model is a versioned MLflow entry.** Seven models, each registered with its
  settings, held-out scores and report; every run names the version it used.
- **The biggest gap is still ground truth.** The flood labels are unreviewed and have no
  heavy-rain days without flooding; landslide and flood outcomes come from news reports. Both
  the flood false-alarm share and the landslide levels are upper bounds or indicative until
  citizen reports (Stage 19) and BMC records arrive.

## Stages against the plan

| Stage | Done when (plan) | Status | Evidence |
|---|---|---|---|
| 9. Heat stress | Heat level per ward on the map | Met | `docs/heat.md`; map, Heat |
| 10. Landslide | PR-AUC and recall on held-out areas | Met; GSI inventory not obtained | `docs/landslide.md` |
| 11. Blending and bust detection | Reliability plot; low-trust cases flagged | Met | `docs/blend.md` |
| 12. Vulnerability and routes | Impact score and nearest shelter per ward | Met; shelters are OSM candidates | `docs/impact.md` |
| 13. Alert engine | Signed alert created and cancelled in a test | Met | `docs/alerts.md`, `tests/test_alerts.py` |
| 14. Official feed | Feed visible on the dashboard | Met; no official alert over Mumbai yet | `docs/official.md` |
| 15. Wrap-up | Demo: heat and landslide risk with impact and routes | Met | `scripts/demo.py`, `docs/landslide_risk.md`, this report |

## What was built

### 9. Heat stress

Apparent temperature (Steadman, shade) as the daily maximum over the IST day. Levels from ERA5
1991-2020 over Mumbai: yellow from 36.9 °C, orange from 37.8 °C, red from 39.4 °C. Day-ahead
forecasts from three models are corrected by quantile mapping; the combination was chosen on
August-December 2024 and scored once on 2025. ERA5 has two land cells over Mumbai, so heat is
city-scale: neighbouring wards get nearly the same level.

### 10. Landslide susceptibility

1 km cells over the Mumbai Metropolitan Region and Raigad, NASA Global Landslide Catalog events
located to 1 km or better (25 cells), XGBoost on terrain, distance to rivers and monsoon rain,
scored on held-out 27 km blocks. PR-AUC 0.004 against 0.0013 for a random guess; recall 56% in
the top 10% of land, 68% in the top 20%. Land cover and road distance score higher but learn
where landslides get reported, so they were left out.

### 11. Blending and trust

Six forecast models (ECMWF, GFS, ICON, JMA, UKMO, GEM) from the Open-Meteo archive, June to
September 2021-2025, blended per cell and day; trust (high, medium, low) from how much they
disagree. Low-trust cell-days busted 4.7% of the time, high-trust 2.8%; heavy-rain forecasts at
low trust busted 17% of the time, at high trust 4%. The blend did not beat Stage 4's simpler
correction on rain amounts, so flood risk keeps Stage 4's rain and takes trust from the blend.
Risk runs carry trust per ward, and the map names low-trust wards.

### 12. Vulnerability, impact and routes

HRSL population (13.2 million in the 24 wards), OSM hospitals and shelter candidates (schools,
community centres; BMC's shelter list is not open), and the OSM road network. A vulnerability
index ranks wards by density, people on low-lying land, and road distance to shelter and
hospital. Impact = probability x people exposed x (0.5 + vulnerability). Routes keep off
segments the run puts at risk in orange and red wards.

### 13. Alert engine

Orange sends at once, red after an operator approves with a password and an authenticator
code. Messages carry `alert_id`, `sequence`, `message_type` (alert, update, cancel), `key_id`,
an expiry and an Ed25519 signature; `GET /v1/alerts/{id}/cap` exports CAP 1.2 that validates
against the OASIS schema. Measured on the 2024-2025 replays, the flood model would have
alerted on 3,404 ward-days, 14 of them confirmed by a flood report; all 24 wards are over the
50% target, so every new flood alert is held for an operator.

### 14. Official feed

SACHET's Maharashtra and all-India feeds are polled; each new CAP message is stored with its
polygons, matched to the wards it covers (5% of a ward's area, or the district code when there
is no polygon), and shown beside HazardLens alerts. Updates and cancels replace the messages
they reference. The first poll stored 11 messages, none over Mumbai (November).

### 15. Landslide risk, integration and model versions

- **Landslide risk per ward** (`models/landslide_risk.py`): Stage 10 susceptibility class
  (high in the top 10% of held-out land, moderate in the top 20%) times three-day rain. The
  levels are the rain that half, a quarter and a tenth of the 48 rain-triggered catalogued
  landslides (2009-2017) came with: 124, 222 and 313 mm. They fall on 16.5%, 5.6% and 1.8% of
  June-September windows. High-susceptibility wards would have been yellow on about 16 days,
  orange on 6 and red on 4 of a monsoon's 122 (2019-2025). First design (yellow at the rain 90%
  of landslides reached) was dropped before the checks were run: that rain fell on 44% of
  monsoon windows.
- **Checks:** 26 July 2005 (Saki Naka) and 18 July 2021 (Chembur, Vikhroli): every ward named
  is red. Both were among the wettest days on record, so this shows the levels reach red when
  they should, not that they tell landslide days from other wet days.
- **Hillsides and routes:** people on or within about 60 m of a slope of 15 degrees or more
  (on the DEM median-filtered over 150 m, so towers in the surface model are not hills):
  about 289,000 people, most in D, S, N, M-E and L. Landslide routes keep off road segments on
  or below hillsides in orange and red wards.
- **18 July 2021 hindcast** (`?hazard=landslide` on the map): 317 to 423 mm in three days; 17
  wards red, E orange, the six low-susceptibility island-city wards yellow. 276,000 people at
  risk (people near hillsides weighted by how landslide-like the rain was), most in S, M-E, N, D
  and L. The routes keep off 48.8 km of road on or below hillsides. No ward's main shelter or
  hospital route changes, since routes start at a ward's population centre, which is not on a
  hill; but 165,000 people, mostly on the hillsides themselves, cannot reach a shelter without
  using one of those roads. That is the useful output: where people have no way down that
  avoids a slope.
- **Model versions:** MLflow with a local SQLite store (`data/mlflow/`). Every training
  command logs a new version when its files change, with settings, held-out scores and the
  report; the alias `current` marks the version the runs load, and each run's `model` field
  names it. Seven models are at v1: flood, tide, rain correction, heat, landslide
  susceptibility, landslide trigger and blend. Each was retrained with its documented command
  to register it with scores, and every retrained report matched the committed one.
- **Demo:** `scripts/demo.py` now also learns the landslide levels, makes today's landslide run
  and the 18 July 2021 hindcast with its routes, and registers every model. Its final checks
  cover heat and landslide impact and routes and the registry.
- **Found on the way:** under pandas 3 the forecast trust per ward came back as plain strings,
  so today's forecast runs (flood and landslide) failed when writing their trust note. Fixed,
  with a test. The committed impact report also counted one hospital more than the code gives;
  it is regenerated.
- **Tests:** 171 (`pytest`), from 157 at Stage 14; the database tests skip themselves when
  PostGIS is not running.

## Changes from the plan

- **Landslide risk on the map** was not a named deliverable of Stage 10 (susceptibility only),
  but Stage 15's demo needs landslide risk with impact and routes, so the rain trigger was
  added here.
- **No GSI inventory.** Bhukosh needs a login and did not respond; the news-based NASA catalogue
  ends in 2017 and misses Taliye (2021) and Irshalwadi (2023).
- **No landslide alerts.** Without a record of the slopes that held, no false-alarm target can
  be set; the alert engine sends flood and heat only.

## Known limits

- Ward-level differences in heat and rain come from 10-25 km grids; only susceptibility,
  hillsides, low-lying land and population vary within the city.
- The flood model still over-warns (Stage 5 labels); every flood alert waits for an operator.
- The landslide catalogue is from news reports, so both the susceptibility map and the rain
  levels learn where and when landslides get reported. Several low-rain events in it are walls
  or buildings giving way.
- Shelters are OSM candidates (schools, community centres), not BMC's designated list.
- SACHET keeps no archive; official alerts can be compared with HazardLens only from the first
  poll on.
- The signing key and the API run on one laptop; the split is in the code, not in hardware.

## First tasks for Semester 3

1. Review the flood labels and add BMC waterlogging records, including heavy-rain days without
   flooding; retrain and repeat the false-alarm count.
2. Keep the SACHET poll running through the 2027 monsoon to compare alerts ward by ward.
3. Ask GSI for the landslide inventory; add Taliye and Irshalwadi and rerun Stages 10 and 15.
4. Then Stage 16 (alert templates in English, Hindi and Marathi) per the plan.

## Reproduce

```bash
git clone <repo> && cd hazardlens
bash start.sh                     # Python env, PostGIS + Redis, wards, map build
source .venv/Scripts/activate     # .venv/bin/activate on Linux/macOS
python -m scripts.demo --serve    # every stage, checks, then the map at http://localhost:8000
python -m models.registry --list  # model versions and their scores
```

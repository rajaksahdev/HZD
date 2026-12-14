# HazardLens: second plan report (Stages 24–43)

From Mumbai's 24 wards to cells, hills and phones: what the second plan built, what it measured,
and what it did not reach. Written 9 December 2026. The first three semesters (Stages 0–23)
are in `docs/report_final.md`.

HazardLens is a decision-support prototype. Official warnings come from IMD, NDMA and the
state authorities. Every run, alert, drill and text in this report is marked TEST.

## Summary

- **From wards to cells, from one city to six places.** Everything is now keyed by H3 cells
  (res-8, about 0.7 km²) in six region packs: Mumbai, Uttarakhand (Alaknanda), Himachal (Kullu
  + Mandi), Sikkim, Wayanad and Nepal (Bagmati), with terrain (HAND, slope), roads, buildings
  and population per cell (Stages 26–27).
- **A fair test before any new model.** A labelled events database (Stage 28), a time machine
  that replays any day with only the data known then (Stage 29), and a test set frozen before
  scoring (2015–2025, Stage 30). Every later model is scored on it by the same harness, and the
  numbers below come straight from its scoreboard.
- **Flood v2 beat its targets; landslide v2 did not.** Mumbai's flood v2 catches all 7 flood
  days of the test set while warning on 10% of monsoon days (v1: 62%). The hill landslide model
  catches most landslide days but only by warning on 84–99% of days, close to "steep slope
  only": daily rain at 25 km does not separate these days. That negative result is kept as it
  is (Stage 32a).
- **Lake bursts get a countdown.** For a burst lake, the path downstream, the cells along it and
  a window of arrival times. For South Lhonak 2023 the reported arrival at Chungthang (2.3 h)
  is inside the window (2.0–7.9 h): one timed check, so a plausibility check, not a validation
  (Stage 32b).
- **The way out works offline.** Safe places checked against flood and landslide ground
  (Stage 34), walking routes per cell and hazard (Stage 35), and signed route packs and street
  maps the phone keeps (Stages 35, 39).
- **The phone app is built and tested against Python.** It checks every signed alert and pack
  byte for byte as the server does (shared vectors), rings a full-screen alarm for red, decides
  from its own cell whether an alert is for it without telling anyone where it is, shows the
  way out offline, and lets people answer "safe" or "need help" (Stages 36–40).
- **After the alert, nobody is left out silently.** A phone that does not confirm within 3
  minutes (red) or 10 (orange) has its backup number texted, from an SMS gateway phone; texted
  replies in three languages reach the console; drills run through the real approval
  (Stage 40).
- **One command runs it all.** `python -m scripts.e2e2` goes from cell risk to a phone's call for
  help and an all-clear in about 5 s of computing, plus up to 30 s waiting for the drill
  operator's next one-time code (`docs/e2e2.md`).
- **What is not done.** The phone checks on real phones (alarm, targeting, walk test, phone
  drill) are written as checklists and wait for one sitting with both phones. The models are
  not validated for real use; the Hindi and Marathi texts still need a native speaker's review.

## Stages against the plan

| # | What | Result |
|---|---|---|
| 24–25 | Project memory, roadmap, project skills | Done: `CLAUDE.md`, `docs/ROADMAP.md`, three skills |
| 26 | H3 grid and region packs | Done: 6 packs, 789 to 12,751 res-8 cells each |
| 27 | Data adapters (ERA5, IMD, Single Runs, GloFAS, DEM, HAND, OSM, population) | Done; GloFAS and IMERG work since 2026-12-09, backfills not run |
| 28 | Event labels | Done: Mumbai floods, 16 hill events, NASA GLC, BIPAD (Nepal); GSI blocked |
| 29 | Time machine replay | Done: every labelled event replayed as at the time |
| 30 | Evaluation harness, model cards | Done: frozen test set, 6 baselines, scoreboard |
| 31 | Flood model v2 (Mumbai, cells) | Done: all targets met |
| 32a | Landslide model v2 | Done; **targets not met** (negative result) |
| 32b | Upstream countdown | Done; one timed check |
| 33 | Ensemble uncertainty | Done; live members daily, no archive exists |
| 34–35 | Safe places, routes, signed route packs | Done |
| 36–39 | Phone app: checks, alarm, own-cell targeting, offline escape map | Built and tested on the PC; phone checks wait |
| 40 | Check-ins, SMS fallback, gateway phone, drills | Built and tested on the PC; phone drill waits |
| 41 | Command center (web) | Done, read only |
| 42 | MCP server | Done, read only, no alert actions |
| 43 | Final demo, report, poster, slides | This report; phone drill pending |

## How well it warns

<!-- tables:start (python -m scripts.report_tables --write) -->
Test set: 2015-01-01 to 2025-12-31 (frozen before scoring, fingerprint `09afa686334d`), scored 2026-12-07 with `python -m evaluation --card all --register`.

**Event days caught, all packs together** (a day counts when the method put the event's cells at orange or red; 90% range by bootstrap):

| Hazard | Method | Caught | Share | 90% range |
| --- | --- | ---: | ---: | --- |
| flood | rain rule, IMD rain | 6 of 15 | 40% | 20%–60% |
| flood | rain rule, ERA5 rain | 11 of 137 | 8% | 4%–12% |
| flood | heavy rain anywhere (IMD) | 10 of 15 | 67% | 47%–87% |
| flood | flood v1 (ward, Stage 5) | 7 of 7 | 100% | 100%–100% |
| flood | **flood v2** (cell, Stage 31) | 7 of 7 | 100% | 100%–100% |
| landslide | rain rule, IMD rain | 1 of 48 | 2% | 0%–6% |
| landslide | rain rule, ERA5 rain | 15 of 353 | 4% | 3%–6% |
| landslide | steep slope only | 350 of 385 | 91% | 89%–93% |
| landslide | landslide v1 (ward, Stage 15) | 0 of 1 | 0% | 0%–0% |
| landslide | rain above the cell's 99th percentile | 21 of 385 | 5% | 4%–7% |
| landslide | **landslide v2** (Stage 32a) | 291 of 375 | 78% | 74%–81% |

**Per pack: what each method catches, and what it costs** (warned: share of monsoon days with any orange cell; area: mean share of the pack's cells at orange or above):

| Pack | Hazard | Method | Caught | Warned days | Area |
| --- | --- | --- | ---: | ---: | ---: |
| mumbai | flood | rain rule, IMD rain | 6 of 7 | 7% | 3% |
| mumbai | flood | heavy rain anywhere (IMD) | 7 of 7 | 27% | 18% |
| mumbai | flood | flood v1 (ward, Stage 5) | 7 of 7 | 62% | 50% |
| mumbai | flood | **flood v2** (cell, Stage 31) | 7 of 7 | 10% | 4% |
| mumbai | landslide | rain rule, IMD rain | 0 of 1 | 5% | 0% |
| mumbai | landslide | rain rule, ERA5 rain | 0 of 1 | 1% | 0% |
| mumbai | landslide | steep slope only | 0 of 1 | 0% | 0% |
| mumbai | landslide | rain above the cell's 99th percentile | 0 of 1 | 0% | 0% |
| mumbai | landslide | **landslide v2** (Stage 32a) | 0 of 1 | 29% | 1% |
| uttarakhand_alaknanda | flood | rain rule, IMD rain | 0 of 4 | 2% | 0% |
| uttarakhand_alaknanda | flood | heavy rain anywhere (IMD) | 1 of 4 | 19% | 2% |
| uttarakhand_alaknanda | landslide | rain rule, IMD rain | 0 of 17 | 3% | 0% |
| uttarakhand_alaknanda | landslide | rain rule, ERA5 rain | 0 of 14 | 2% | 0% |
| uttarakhand_alaknanda | landslide | steep slope only | 17 of 17 | 100% | 80% |
| uttarakhand_alaknanda | landslide | rain above the cell's 99th percentile | 1 of 17 | 10% | 1% |
| uttarakhand_alaknanda | landslide | **landslide v2** (Stage 32a) | 16 of 17 | 92% | 66% |
| himachal_kullu_mandi | flood | rain rule, IMD rain | 0 of 2 | 1% | 0% |
| himachal_kullu_mandi | flood | heavy rain anywhere (IMD) | 2 of 2 | 14% | 1% |
| himachal_kullu_mandi | landslide | rain rule, IMD rain | 0 of 17 | 1% | 0% |
| himachal_kullu_mandi | landslide | steep slope only | 17 of 17 | 100% | 75% |
| himachal_kullu_mandi | landslide | rain above the cell's 99th percentile | 1 of 17 | 10% | 1% |
| himachal_kullu_mandi | landslide | **landslide v2** (Stage 32a) | 12 of 17 | 86% | 50% |
| sikkim | flood | rain rule, IMD rain | 0 of 2 | 4% | 0% |
| sikkim | flood | heavy rain anywhere (IMD) | 0 of 2 | 36% | 4% |
| sikkim | landslide | rain rule, IMD rain | 0 of 11 | 8% | 0% |
| sikkim | landslide | steep slope only | 10 of 11 | 100% | 73% |
| sikkim | landslide | rain above the cell's 99th percentile | 0 of 11 | 12% | 2% |
| sikkim | landslide | **landslide v2** (Stage 32a) | 9 of 11 | 99% | 74% |
| wayanad | landslide | rain rule, IMD rain | 1 of 2 | 6% | 0% |
| wayanad | landslide | rain rule, ERA5 rain | 0 of 1 | 3% | 0% |
| wayanad | landslide | steep slope only | 2 of 2 | 100% | 5% |
| wayanad | landslide | rain above the cell's 99th percentile | 0 of 2 | 9% | 0% |
| wayanad | landslide | **landslide v2** (Stage 32a) | 2 of 2 | 84% | 6% |
| nepal_bagmati | landslide | rain rule, ERA5 rain | 15 of 337 | 6% | 1% |
| nepal_bagmati | landslide | steep slope only | 304 of 337 | 100% | 70% |
| nepal_bagmati | landslide | rain above the cell's 99th percentile | 19 of 337 | 13% | 2% |
| nepal_bagmati | landslide | **landslide v2** (Stage 32a) | 252 of 327 | 95% | 51% |
<!-- tables:end -->

How to read these tables:
- **Catching is cheap; warning rarely is the hard part.** "Steep slope only" catches 91% of
  landslide days by warning every day. A useful method must catch days while warning on few.
- **Flood v2 is the one that does both** in Mumbai: as many flood days as any method, on 10% of
  monsoon days and 4% of the city on average. The cell cut (HAND ≤ 1 m) has a price: counting
  every cell of a flooded ward, 55% of flooded cell-days are at orange (rule: 66%), and
  ward-level labels cannot show that the warning lands on the right cells (Stage 31).
- **Landslide v2 is close to slope-only** in every hill pack: 84–99% of days warned. Daily rain
  at 25 km does not tell catalogued landslide days apart; finer rain (IMERG, radar) and slope
  failure data (GSI) are the next inputs, not a retuned model (Stage 32a).
- **ERA5 under-counts extreme rain** (Mumbai 2 Jul 2019: about 38 mm against IMD's 375 mm), so
  every rule run on ERA5 misses; IMD (India) and IMERG (Nepal, since 2026-12-09) are needed.

## The phone, after the alert

Measured in the end-to-end run (`docs/e2e2.md`), on this laptop:

- **Delivery** of one drill alert to the CAP feed, the region's Firebase topic and the ward's
  SMS subscribers takes under 0.2 s. The Firebase message (signed alert plus wording in three
  languages) fits in about 2.1 KB of Firebase's 4 KB.
- **On the phone,** checking the signature and deciding from its own cell takes under 1 ms (PC
  timing; the Kotlin core runs the same rules on the same vectors).
- **A changed field** fails the signature; the phone in another ward keeps quiet; the route pack
  and street map pass the check with the keys the app ships.
- **SMS fallback:** no text before 3 minutes, exactly one at 3 min 05 s for a red alert without a
  receipt; the reply "मदत हवी" is read as a call for help, linked to the alert and confirmed by
  text; the cancel follows by SMS.
- **The console** counts check-ins and lists calls for help with masked numbers; a full number
  needs a fresh authenticator code and is logged.

On real phones (vivo, Android 14; Samsung, Android 12): **not yet measured.** The checklists are
`docs/alarm.md`, `docs/targeting.md`, `docs/escape_map.md` and `docs/drills.md`; their results go
into the section below.

### Phone drill results

Pending: one sitting with both phones (push to ring, receipt, SMS fallback time, reply round
trip, walk test).

## Safety, checked again

- **Every alert stays TEST.** Drills are TEST and carry `drill-` runs; the drill operator can act
  on nothing else and cannot use the console; the SMS outbox refuses a live text while
  `ALERTS_LIVE` is off.
- **Signing is unchanged** (Ed25519, alert key `hzd-`); packs use a separate key (`hzp-`), and
  each kind refuses the other. The phone ships only public keys.
- **Approval and 2FA are unchanged.** The drill operator goes through the same `approve_as` with
  its own TOTP secret; codes are used once (a drill dated ahead uses up its codes until then,
  which the end-to-end run met and now avoids).
- **Privacy:** the phone's place never leaves it, except as a res-8 cell with "need help"; numbers
  are sealed; the gateway key never appears on a command line; an unknown number that texts in
  is stored sealed and never answered.

## Limits to state

- **Not validated for operational use.** The test set is small for floods (7 Mumbai days) and
  coarse for landslides (BIPAD points are ward centres; GSI not available).
- **Landslide v2 is not useful as a warning** (warns nearly every day). Use it as a map of where,
  not a forecast of when.
- **The countdown has one timed check** and no flood physics (no volume, no attenuation).
- **Ensembles have no past archive,** so their skill is measured on 2026 only.
- **Phones:** everything phone-side is tested on the PC against shared vectors; the real-phone
  checks are pending. Android may still delay or block a full-screen alarm on some makers' phones.
- **SMS:** an ordinary SIM (about 100 texts a day) is fine for drills, not for a city; a real
  service needs a bulk provider with DLT registration.
- **Languages:** Hindi and Marathi texts are not reviewed by a native speaker; until they are,
  only TEST alerts use them.

## What would make it real

1. A native-speaker review of the Hindi and Marathi templates and SMS replies.
2. GSI landslide inventory and zonation; IMERG and GloFAS backfills; finer rain (radar).
3. The phone checks on more phones and Android versions, then a pilot with a ward office.
4. A bulk SMS provider (DLT) behind the same outbox, and a monitored gateway.
5. An agreement with the authority that issues warnings: HazardLens stays decision support.

## Reproduce

```bash
docker compose up -d db redis
python -m scripts.e2e2 --report docs/e2e2.md        # the chain, 5-35 s
python -m evaluation --card all                      # the scores (long)
python -m scripts.report_tables --write              # the tables above, from the scoreboard
pytest -q                                            # the tests
cd android && ./gradlew :core:test :app:assembleDebug :gateway:assembleDebug
```

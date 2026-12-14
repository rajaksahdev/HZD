# HazardLens roadmap

Stages 0–23 (the three-semester plan) are done: see the table in `CLAUDE.md`, the sections of
`README.md` and `docs/report_final.md`. This file tracks the second plan, Stages 24–43.

One stage per session: plan → approval → build → tests → commit → short report → stop until
"next". A stage note for each is in `docs/stages/stage-XX.md`. External inputs are explained in
`docs/NEEDS_FROM_ME.md`; a stage whose input is missing puts it behind config, is marked
**blocked** with exactly what's needed, and finishes everything else.

Status: **done** (committed) · **next** · **blocked** · **planned**

| Stage | Title | Status | Needs from me | Date done |
|---|---|---|---|---|
| 24 | Project memory and roadmap | done | — | 2026-12-01 (7426cf3) |
| 25 | Project skills | done | — | 2026-12-01 (d6b93bb) |
| 26 | India grid (H3) and region packs | done | Verified LGD codes (optional; Census 2011 codes stored) | 2026-12-01 (4483c16) |
| 27 | Historical data adapters | done (GloFAS key received 2026-12-09; adapter updated to the renamed EWDS fields, backfill not run) | — | 27b: 2026-12-05 (d428f2c); 27a: 2026-12-05 (0c95146) |
| 28 | Event labels database | done (GSI **blocked**) | GSI landslide inventory shapefile; COOLR export link (optional) | 2026-12-05 (42afa18) |
| 29 | Time machine replay and synthetic data | done | — | 29a: 2026-12-05 (61426e7); 29b: 2026-12-05 (b685494) |
| 30 | Evaluation harness and model cards | done | — | 2026-12-07 (dbe306f) |
| 30b | Nepal pack, BIPAD landslide labels, NASA IMERG adapter | done (Earthdata login received 2026-12-09, one-day download checked; backfill not run) | — | 2026-12-07 (8858493) |
| 31 | Flood model v2 (Mumbai) | done | — | 2026-12-07 (797e748) |
| 32a | Landslide model v2: rain against each cell's own normal, region holdout (split from 32, accepted 2026-12-07) | done; targets not met (negative result, see card); GSI zonation **blocked**, slope step used | GSI susceptibility zonation for Chamoli and Rudraprayag (NEEDS_FROM_ME item 3) | 2026-12-07 (9c55d94) |
| 32b | Upstream countdown: glacier lakes and river travel time (Kedarnath, South Lhonak, Melamchi, Rasuwagadhi) | done (Hi-MAG lakes, CC BY 4.0; Wang et al. 2020 host unreachable); one timed check only | — (GloFAS stays blocked) | 2026-12-08 (9148895) |
| 33 | Ensemble uncertainty: live ECMWF + GEFS members (daily, no archive exists) and 50 rain scenarios per past run, fitted on 2026 | done; scenarios beat the single run on rain (Mumbai heavy-day skill 0.27-0.32), very heavy and hills weak | — (the live part needs a daily run) | 2026-12-08 (a53ab3c) |
| 34 | Safe places: OSM candidates checked against HAND, slope, steep ground above, lake corridors and roads; capacity from floor area (Sphere 3.5 m²); nearest per cell, least-exposed tier for the hills | done; Mumbai 522 of 920 safe, Himalayan packs rely on the least-exposed tier; official lists optional (NEEDS_FROM_ME item 12) | Official shelter lists if you get them (optional) | 2026-12-08 (62ece70) |
| 35 | Hazard-aware routing and signed evacuation packs: walking routes per cell for fixed hazard profiles (flood: HAND < 3 m or lake corridor; landslide: 25° slope or above), Tobler walking time, least-exposed routes in the hills; route packs signed with a separate pack key (hzp-), 30-day expiry, shared route fragments (packs 0.1–2.3 MB) | done; most people in Mumbai, Wayanad and Nepal within an hour of a safe shelter, the Himalayan packs far from one | — | 2026-12-08 (e2f3984) |
| 36 | Android app skeleton: Kotlin core (canonical JSON, Ed25519, pack and alert checks identical to Python, tested on shared vectors), Compose app that downloads, checks and keeps route packs, TEST banner; CI builds the APK | done | — (Android SDK installed 2026-12-08) | 2026-12-08 (02e0de3) |
| 37 | Alarm pipeline: signed alerts to the app by Firebase (channel `fcm`, sealed tokens per ward) or pulled from the API, one checked path on the phone (alert key only, sequence kept across restarts); red rings a full-screen alarm, orange notifies, cancel clears; tested on a fake Firebase and shared vectors | built; phone checks next | Inputs received 2026-12-09 (Firebase, 2 phones): run the checklist in `docs/alarm.md` | 2026-12-08 (2b426c9) |
| 38 | Privacy-preserving cell targeting: each alert goes to the region's Firebase topic (TEST and live apart, logged once as `fcm_topic`); the phone computes its own H3 cell (h3-java, same cells as Python) and reads its wards from a signed `areas` map in the route pack, so only alerts for its wards ring or notify (unknown place: all of the region); position and cell never leave the phone | built; phone checks next | Inputs received 2026-12-09 (Firebase, 2 phones): run the checklist in `docs/targeting.md` | 2026-12-08 (8738721) |
| 39 | Offline escape map: a signed street map per region (OSM roads, water, area outlines; 0.5–3.5 MB; pack key, own format, 180-day expiry) drawn by the app on a Canvas with the cell's route; "follow the line" guidance (dot, compass arrow, metres and minutes left, next turn, off-route warning with re-route, arrival) matching Python on shared vectors; "Show the way" from the alarm | built; phone checks next | Phones received 2026-12-09 (no 2 GB one): run the walk test in `docs/escape_map.md` | 2026-12-08 (4858652) |
| 40 | After-alert status, SMS fallback, drills: opt-in check-ins (receipts, safe / need help from the app, cell with help only), SMS fallback after 3 min red / 10 min orange without a receipt, SMS gateway app on phone B (signed bridge over USB, 80/day cap), SMS replies read in en/hi/mr, console check-ins and calls for help (reveal with a fresh code, logged), drill operator through real approval (TEST `drill-` alerts only) and drill reports | built; phone drill next | Phones and SIM received 2026-12-09: run the phone drill in `docs/drills.md` | 2026-12-09 (b24aa0c) |
| 41 | Advanced web UI and command center: read-only TEST view per area (safe places, gaps, walking times per hazard profile, routes on click, busiest shelters, glacial lakes with burst what-if, route pack, live ensemble); done before 37–40, which wait for Firebase, phones and SMS | done | — | 2026-12-08 (3af6fed) |
| 42 | Read-only MCP server (stdio): 15 read tools over the public API's GET routes (regions, command center, Mumbai risk and alerts, safe places, routes, lakes, replays) and one `run_replay` tool marked readOnlyHint false; no alert actions | done | — | 2026-12-08 (b1d74cb) |
| 43 | Final demo and report: `scripts/e2e2.py` runs the second plan's chain (cell risk, lake countdown, drill alert, region broadcast, own-cell decision, offline route and map, check-ins, SMS fallback, SMS reply, console, all-clear) with timings (`docs/e2e2.md`); `docs/report_plan2.md` with score tables generated from the scoreboard; poster and slides for both plans; viva runbook `docs/demo.md` | built; phone drill next | The phone sitting (Stages 37-40 checklists, then the drill): its times go into the report | 2026-12-09 |

Outside the numbered stages (2026-12-07, asked for by the user): **area pages** on the map for
all five packs, Mumbai live and the four hill packs as TEST replays of past disaster days
(`docs/areas.md`). Stage 41 builds on them.

## Decisions recorded for Stage 27a (weather and river adapters)

Asked on 2026-12-01, before Stage 26 was built:
- Layout: fetchers in `pipelines/sources/`, one command `python -m pipelines.ingest --region
  --source --start --end`, and a committed `catalog.yaml` at the repo root (not
  `data/catalog.yaml`, which git ignores); the data-adapter skill is updated to match.
- Open-Meteo is queried once per **res-5** cell centre and copied down to res 7/8; one month is
  fetched first and its real call cost reported before the backfill.
- Single Runs: the adapter and its tests are built; Sikkim 2023 and Wayanad 2024 are fetched
  when their packs exist (Stage 29). How far back Single Runs goes is checked and recorded.
- GloFAS: `EWDS_API_KEY` is not in `.env`, so the adapter is built and tested with a fixture
  and the source is marked **blocked**.
- IMD years already on disk: 2005, 2007-2017, 2019-2025; still to fetch: 2000-2004, 2006, 2018.

Done in 27a (2026-12-05): one month cost 126 calls for Uttarakhand's 57 query cells, so ERA5
was backfilled for June-September 2015-2025 in both packs; IMD is complete 2000-2025; Single
Runs reach back to 2024-05 (`ecmwf_ifs`) and 2026-05 (others); GloFAS is blocked. Mumbai's
population now comes from HRSL (13.2 M) instead of WorldPop constrained (4.07 M).

## Moved out of Stage 26

Keying risk outputs and alerts by cell (`cell_risk`, cell lists in signed alerts) comes with the
stages that first need it: 29 (replay), 31 (flood v2) and 38 (cell targeting). Himachal,
Sikkim and Wayanad packs come with Stage 29.

Split of Stage 29 (accepted 2026-12-05): **29a** is the time machine on the two existing packs
(`replay/`, separate `hazardlens_replay` database, `cell_risk`, baseline rule, scale and shift
scenarios; `docs/stages/stage-29a.md`). **29b** added the Wayanad, Sikkim and Kullu + Mandi packs and
replayed their events (`docs/stages/stage-29b.md`). Replays produce risk levels only; drills with alerts are Stage 40.

## Order and dependencies

26 → 27 → 28 → 29 → 30 is the backbone: cells and region packs, then the data, the labels, the
replay and the harness that every later model is judged with. 31–33 are models judged by 30.
34–35 need HAND and roads from 27. 36–40 are the phone, in order. 41–42 sit on top of the API.
43 needs all of them.

## Not needed

Earthdata (NASA): only IMERG would need it. Hourly rain comes from Open-Meteo's ERA5 archive
instead (no account; coarser, about 25 km), so it is skipped. See `docs/NEEDS_FROM_ME.md`.

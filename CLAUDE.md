# HazardLens: read this first

Multilingual early-warning prototype for floods, heat and landslides. Pilot: Mumbai's 24 BMC
wards (`A`, `F-N`, `K-W`, ...), messages in English, Hindi and Marathi. Decision support only:
official warnings stay with IMD, NDMA and the state. The full story is in `README.md` (a section
per stage); results and limits are in `docs/report_sem1.md`, `report_sem2.md`, `report_final.md`, and for
the second plan `docs/report_plan2.md` (viva: `docs/demo.md`, `docs/slides/`).

## Status

- Stages 0–23 (the three-semester plan in `hzd.pdf`, outside the repo) are done, plus the map
  redesign `cf97482` and the area pages after 29b (`docs/areas.md`).
- Second plan, Stages 24–43: `docs/ROADMAP.md`. External inputs: `docs/NEEDS_FROM_ME.md`.
- **One stage per session:** plan → user approves → build → tests → commit → short report →
  stop until the user says "next". Follow `.claude/skills/hazardlens-stage/SKILL.md`.

## Stages 0–23

| # | What | Commit |
|---|---|---|
| 0–1 | Project setup, ward loader, ingestion pipeline (raw zone with checksums) | e850e9d |
| 2 | Schema, range and gap checks; Isolation Forest fault detector | 22cfca7, 14deaef |
| 3 | Static ward features, flood label table | ad89e2b |
| 4 | Forecast core: bias correction, skill table | b28a19c |
| 5 | Harmonic tide model, XGBoost flood model (over-warns: dry-day-only negatives) | dc0d9c2 |
| 6 | Risk runs in PostGIS, FastAPI risk endpoints, MapLibre map | 3c12cc9 |
| 7 | Replay mode with archived forecasts and lead time | bdea8da |
| 8 | Semester 1 wrap-up, demo from a fresh clone | a1720a8 |
| 9 | Heat stress per ward from apparent temperature | a3f8934 |
| 10 | Landslide susceptibility, MMR and Raigad | 93fe45f |
| 11 | Six-model forecast blend, trust from model disagreement | e399de6 |
| 12 | Ward impact, shelters, evacuation routes | 57f5925 |
| 13 | Alert engine: Ed25519 signing, CAP 1.2, operator approval with 2FA | 450fb48 |
| 14 | Official SACHET alerts beside ours | ea87a85 |
| 15 | Landslide risk per ward, MLflow model registry, Semester 2 report | ffd60c2 |
| 16 | Alert templates en/hi/mr, voice (MMS-TTS), picture cards | 3f9c560 |
| 17 | Multilingual assistant: template answers, official guidance in pgvector | 94801ce |
| 18 | Delivery: CAP feed, web push, simulated SMS, logged by channel | d5b0aad |
| 19 | Citizen reports: photo checks, metadata removal, validation score | 04b2596 |
| 20 | Feedback loop: drift check, retraining, promotion rule with 2FA | c3bc2b4 |
| 21 | Offline relay simulation: coverage sweep, attack test | 567db64 |
| 22 | Operator console: approvals, cancels, reach, false alarms | 338f020 |
| 23 | End-to-end TEST run, final report, poster | d5e602c |

## How to run

```bash
docker compose up -d db redis            # PostGIS + pgvector on 5433, Redis on 6379 (start Docker Desktop first)
source .venv/Scripts/activate            # Git Bash on Windows (.venv/bin/activate elsewhere)
uvicorn api.main:app --port 8010         # API + built map; port 8000 is taken on this machine
python -m console                        # operator console, http://127.0.0.1:8020 only
python -m console --at 2025-08-19T07:00+05:30   # a drill, acting as at that time
cd web && API_URL=http://localhost:8010 npm run dev   # map dev server on 5173
python -m scripts.demo --serve --port 8010            # build everything missing, then serve
python -m regions.build --region mumbai              # region pack cells (Stage 26), --list to see them
python -m pipelines.ingest --region mumbai --source all   # DEM, HAND, OSM, population (Stage 27b); --check
python -m pipelines.ingest --region mumbai --source era5 --start 2024-06-01 --end 2024-09-30   # dated (27a)
python -m pipelines.events --region mumbai          # event labels database (Stage 28), --list
python -m replay --region mumbai --at 2025-08-19T00:00+05:30   # time machine per cell (29a), TEST
python -m replay --events --report docs/replay_cells.md       # replay every labelled event (29b)
python -m evaluation --card all --register                    # frozen test set -> docs/model_cards/ (30)
python -m models.flood_v2 --train   # flood v2 (31); landslide_v2 --train (32a); models.upstream --pack P --lakes (32b)
python -m pipelines.sources.ensemble   # live ECMWF + GEFS members, run DAILY (33: no archive exists)
python -m models.ensemble --fit --bootstrap   # rain scenarios (2026) + refits; --live --pack P (33)
python -m models.safe_places --all          # safe places per pack (34; after --source osm_buildings)
python -m models.routing --all               # walking routes per cell and hazard profile (35)
python -m models.route_pack --all            # signed route packs (35; once: python -m alerts.pack_keys --new)
python -m models.map_pack --all              # signed offline street maps (39), docs/escape_map.md
cd android && ./gradlew :core:test :app:assembleDebug :gateway:assembleDebug   # Android (36, 40); vectors: python -m scripts.android_vectors
python -m mcp_server                          # MCP server, stdio (42): read tools + run_replay, docs/mcp.md
python -m delivery.send                       # also to the app by Firebase (37; skipped until secrets/fcm.json), docs/alarm.md
                                              # + region topic per alert, phones filter by own cell (38), docs/targeting.md
                                              # + SMS fallback when a checked-in phone did not confirm (40), docs/status.md
python -m delivery.sms_bridge                 # SMS bridge for the gateway phone, 127.0.0.1:8030 (40); --pair: delivery.gateway
python -m drills run --ward K-W --level red --watch 15   # TEST drill end to end (40), docs/drills.md
python -m scripts.e2e2 --report docs/e2e2.md  # second plan's chain, cell risk to a call for help (43)
python -m scripts.report_tables --write       # report_plan2.md score tables from the scoreboard (43)
```

Fresh machine: `bash start.sh` (venv, hooks, database, wards, map). Secrets: copy `.env.example`
to `.env`; keys are made with `python -m alerts.keys --new` and `python -m delivery.keys --new`.

## Tests

```bash
docker compose up -d db redis            # without the database, pytest hangs on DB tests
pytest -q                                # 797 tests (2 skips for Nepal by design) at Stage 43; Kotlin: 25 in android/core
ruff check . && ruff format --check .    # pre-commit runs ruff on every commit
```

Never delete, skip or loosen a test to get green. Report real counts and failures.

## Folder map

```
api/          FastAPI app (main.py), Pydantic schemas (schemas.py), tables (db.py), settings (config.py)
pipelines/    raw/clean zones (store.py), pilot grid, sources/ (one fetcher per source), QC, runner
models/       forecast, tide, flood(_v2), landslide(_v2), monotone, upstream, ensemble, safe_places, routing, route_pack, map_pack, risk, replay, heat, blend, impact, landslide_risk, registry
alerts/       keys (Ed25519), pack_keys (route packs, 35), operators (scrypt + TOTP), engine (rules, signing), cap, render, voice, card, templates/
assistant/    understand, answer (templates, no LLM), retrieve (pgvector), eval, guidance/
delivery/     keys, seal (sealed contacts), subscribers, channels (CAP feed, web push, simulated/gateway SMS, Firebase + region topics), send,
              outbox + fallback (SMS after a missed receipt), gateway (signing, pairing) + sms_bridge (40)
status/       after-alert check-ins (checkins), SMS replies (replies: en/hi/mr, sms: receive) (40)
drills/       drill operator (real approval, own TOTP), run, report -> docs/drills/ (40)
reports/      citizen reports: intake + score, photos (metadata removal), review (operator validation)
feedback/     cycle.py: compare, drift, retrain, promotion rule
relay/        phone-side rules: relay simulation and attack test, alarm (37-38), escape guidance (39)
replay/       time machine per cell (Stage 29a): own database hazardlens_replay, as-of rain,
              baseline rule, synthetic scenarios; reads live tables only, everything TEST
evaluation/   Stage 30 harness, read only: testset.yaml (frozen split + fingerprint), methods,
              scores, cards -> docs/model_cards/ (scoreboard.json = what Stages 31-32 must beat)
regions/      6 region packs (<name>/region.yaml) and build.py: H3 res-7/8 cells, admin shares, elevation
              mumbai, uttarakhand_alaknanda; event packs (29b) wayanad, sikkim, himachal_kullu_mandi;
              nepal_bagmati (30b: country NPL, geoBoundaries districts, BIPAD labels, no IMD)
              (pipelines/ingest.py + terrain.py add HAND, OSM and population per pack; catalog.yaml lists downloads)
console/      operator console (FastAPI, 127.0.0.1:8020), auth (fresh second factor), views, static/
scripts/      load_wards, demo (whole demo), e2e (Stage 23 run) and e2e_report, e2e2 (Stage 43 run), report_tables
mcp_server/   MCP server (42, stdio): read tools over the API's GET routes, one run_replay; no alert tools
android/      phone app (36-40): core (plain Kotlin checks, alarm rule, H3 cells, escape guidance + map, gateway signing, same as Python) + app (Compose, alarm, own-cell filter, escape map, check-ins) + gateway (SMS gateway app for phone B), docs/android.md, alarm.md, targeting.md, escape_map.md, status.md
web/          map (React + MapLibre): App.jsx Mumbai wards, Region.jsx hill areas (TEST replays),
              Command.jsx command center (41, read-only TEST), common.jsx, words.js (en/hi/mr UI labels);
              API for areas: api/regions_view.py, command_view.py
docker/db/    database image: PostGIS 16-3.4 + pgvector
labels/       flood_events.csv (Mumbai wards), hill_events.csv (16 hill events), upstream_starts.csv (32b)
tests/        pytest suite
docs/         topic docs, reports, stages/ (one note per stage from 24), skill-evals/, poster/
.claude/skills/  hazardlens-stage, hazardlens-data-adapter, hazardlens-eval
data/         downloads and outputs (gitignored)      secrets/  private keys (gitignored)
```

## Safety rules (never break these)

- **Every alert stays TEST.** A message is live only if its run is live and `ALERTS_LIVE=1`.
  Never set, default or route around that. Demo, replay, drill and hindcast runs are TEST, and
  TEST data never trains the real model (use a sandbox, as `scripts/e2e.py` does).
- **Never weaken Ed25519 signing** (`alerts/keys.py`). No unsigned path, no skipped check, no
  test-only bypass. The private key is read by the engine and console only, never by the API.
- **Never weaken operator approval and 2FA** (`alerts/operators.py`, `console/auth.py`). Holds
  for red, low trust and wards over their false-alarm target stay; approve, cancel, validate
  and promote need password + TOTP; the console needs both factors within 5 minutes.
- **No hardcoded secrets.** Values in `.env`, keys in `secrets/`, empty keys in `.env.example`;
  tests use fake values.
- **Keep every test passing.**

Accepted decisions (2026-12-01):
1. **Drill mode:** an automatic drill operator approves through the real `approve_as` with a
   TOTP code from a drill-only secret. Nothing ever skips approval.
2. **Route packs (Stage 35):** signed with a separate pack key, never the alert key. Phones ship
   both public keys and reject a pack signed with the alert key and an alert signed with the
   pack key.
3. **MCP server (Stage 42):** replay is split into a read-only summary tool and a run tool
   marked as writing (`readOnlyHint: false`). No tool approves, sends or cancels alerts.

## Repo rules

- Modules exchange the Pydantic models in `api/schemas.py`, keyed by `ward_id`; changing one
  means bumping `SCHEMA_VERSION` (1.6 now) with a note.
- Training data is split by time, never randomly. Settings come from `api.config.settings`.
- Schema changes from Stage 26 on are SQL files in `api/migrations/`, applied once by `init_db()`.
- A point's res-7 cell is the parent of its res-8 cell (H3 cells don't nest exactly).
- Commit only after the user says OK; stage explicit paths, never `git add -A`; the user pushes.
- An external input that is missing goes behind config, and the stage is marked BLOCKED in
  `docs/ROADMAP.md` with exactly what's needed; the rest of the stage is finished.

## Working notes

- Install packages with `python -m uv pip install --python .venv PKG` (no pip in .venv), then
  add them to `requirements.txt` and the lock.
- pandas is 3.x: a str column turns `None` into NaN.
- Open-Meteo archives allow about 12 requests an hour: on a 429, wait and rerun (steps resume).
- Docker Desktop is often not running: start it before tests.

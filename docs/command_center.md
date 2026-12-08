# Command center (Stage 41)

The web map now has a second view, the **Command center**. Open it with the switch at the right
of the area bar, or with `/?area=sikkim&view=command`. It works for every area. It is
**read-only and TEST**: it shows a planning picture, and nothing on it sends, approves or
cancels an alert. Those actions stay in the operator console (`python -m console`, password and
a fresh second factor), as decided on 2026-12-08.

## What it shows

| Part | Source |
|---|---|
| **People, safe shelters, capacity, gaps, safe hospitals** | `safe_places`, `cell_safe_places`, `cells` (Stage 34) |
| **Map: safe places, the places that failed the rule, gaps** | `/safe-places`, `/safe-places/gaps` (Stage 34) |
| **Walking-time table** | `cell_routes` (Stage 35), one row per hazard profile. Columns: share of people within 30 and 60 minutes of a safe shelter, within 60 minutes of any place (least-exposed included), and whose route uses a flagged road |
| **Routes from a clicked point** | `/cell` → `/cells/{cell}/routes?profile=` (Stage 35). Least-exposed places are labelled NOT safe by the rule |
| **Busiest safe shelters** | `people_nearest` against capacity, with the overload factor |
| **Glacial lakes, and a burst's what-if corridor** | `data/processed/upstream/{pack}_lakes.json` and `models.upstream.countdown` (Stage 32b). Click a lake or its id: cells colour by arrival at 10 m/s (≤ 1, 3, 6 h) |
| **The phones' route pack** | `route_packs` (Stage 35): sequence, size, expiry |
| **Live ensemble** | `forecast_member_days` (Stage 33): last collected run |

## API (GET only, `api/command_view.py`)

| Route | Returns |
|---|---|
| `GET /v1/regions/{name}/command` | The summary above as one JSON object, with `test: true` and a note |
| `GET /v1/regions/{name}/lakes` | Hi-MAG lakes of 0.1 km² or more, with people reached within 1, 3 and 6 hours, and a point per lake |
| `GET /v1/regions/{name}/lakes/{gl_id}/countdown` | GeoJSON of the burst corridor's res-8 cells: `km`, `fast_h`, `slow_h`, `people` |
| `GET /v1/regions/{name}/cell?lat=&lon=` | The pack's res-8 cell holding a point (404 outside the pack) |

`command_view.py` imports nothing from `alerts` or `replay`. A test checks that, and that every
route is GET (`tests/test_command_view.py`, 6 tests).

## What it shows today

| Area | People | Safe shelters | Over 2 km from one | Within 30 min, normal / flood |
|---|---|---|---|---|
| Mumbai | 132.2 lakh | 522 of 920 | 4.2 lakh (3%) | 93% / 80% |
| Sikkim | 7.2 lakh | 1 of 60 | 7.1 lakh (99%) | 0% / 0% |
| Uttarakhand | 6.9 lakh | 1 of 43 | 6.9 lakh (100%) | 0% / 0% |

The hill numbers are the Stage 34 finding: OSM has almost no mapped shelters on safe ground in
the hills. The view makes that gap visible; it does not fill it.

## Limits

- **Hindi and Marathi:** the switch, the banner and the headings are translated; the rest
  falls back to English (draft labels, like the rest of the map).
- **No live alert state.** Alerts, approvals and reach are in the operator console (Stage 22).
  The public map does not show pending approvals.
- **A countdown is computed on request** (about 1–2 s per lake). It is a what-if from Stage
  32b's fixed speeds, not a forecast that the lake will burst.
- **Ensemble chances are not drawn yet.** Only the last collected run is reported, until a
  monsoon of live members has been scored (Stage 33).

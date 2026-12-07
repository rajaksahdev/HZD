# Areas on the map (after Stage 29b)

Before this change the map showed only Mumbai's 24 wards. The four hill packs (Stage 29b) and
the cell replays existed only in the database and in `docs/replay_cells.md`. Now an **area
switch** sits under the top bar:

| Area | What the page shows |
|---|---|
| Mumbai (**live**) | The ward page as before: live forecast, alerts, reports, push. |
| Uttarakhand: Chamoli and Rudraprayag | Past disaster days and their replays (TEST). |
| Himachal Pradesh: Kullu and Mandi | Past disaster days and their replays (TEST). |
| Sikkim | Past disaster days and their replays (TEST). |
| Kerala: Wayanad | Past disaster days and their replays (TEST). |

An area page shows:
- the district borders, every reported disaster as a dot, and the picked day's events ringed;
- the res-8 cells the Stage 29 baseline rule put at yellow, orange or red that morning (lead 0);
- for the picked day: the level on the cells where it happened, the cells at orange or red across
  the area, the people in them, the most rain, and which rain was used (a forecast at least 6 h
  old, or measured ERA5 rain as a perfect forecast for days before the forecast archive);
- days that could not be replayed and why (no rain data held, or no rain rule for avalanches);
- a TEST band and the ERA5 limit in words. Nothing on these pages is a warning.

The address keeps the view: `/?area=himachal_kullu_mandi&day=2023-07-09&lang=hi`.

## API (read-only)

| Route | Returns |
|---|---|
| `GET /v1/regions` | Every pack: title, bbox, languages, live or not, cells, people, districts, events, replayed days |
| `GET /v1/regions/{name}/outline` | District (and Mumbai ward) polygons, simplified |
| `GET /v1/regions/{name}/events` | Event days with the lead-0 replay summary or the reason there is none; event points |
| `GET /v1/regions/{name}/replay?day=&hazard=` | GeoJSON of the yellow-and-up cells of that day, with counts and people |

`api/regions_view.py` is the only module outside `replay/` allowed to read replay results
(`tests/test_replay_cells.py`, decided 2026-12-07). It reads non-synthetic runs only, has GET
routes only, and nothing but `api/main.py` imports it, so replay output still never reaches a
model, an alert, feedback or delivery.

## Limits

- The hill areas have no live forecast: that comes with Stage 32 (hill model) and later.
- Most disasters stay green or yellow, because ERA5 rain is far under the gauges on extreme
  days, and glacier lake floods (Sikkim 2023) have no rain signal. 22 event days are replayed
  in the four hill packs (Uttarakhand 17, Himachal 2, Sikkim 2, Wayanad 1); most older GLC
  days there have no ERA5 window held, so they are listed as not replayed.
- Mumbai's own cell replays (2017-08-29 and 2020-08-05 reached red) are not on the Mumbai page
  yet, which keeps its ward view; the API serves them for `mumbai` as well.
- Hindi and Marathi labels are drafts, like the rest of the page. Wayanad's alert language would
  be Malayalam and Sikkim's Nepali: neither has templates yet.

Tests: `tests/test_regions_view.py` (24, against the built packs; skipped without the database).

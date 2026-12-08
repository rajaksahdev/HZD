# Stage 41: Command center (web)

Date: 2026-12-08 · Status: done, committed 2026-12-08

**Order changed:** Stages 37–40 wait for Firebase, the two phones and an SMS number
(NEEDS_FROM_ME items 6–8). The user chose on 2026-12-08 to do 41 and 42 first.

**Plan accepted on 2026-12-08:** the command center is a read-only view on the public web map,
for every area, marked TEST. Approving alerts stays in the operator console.

## What changed

- **`api/command_view.py`:** four GET routes: the summary per area, lakes, a lake countdown, and
  point → cell. It has no write route and imports nothing from alerts or replay.
- **`web/src/Command.jsx`:** the view.
  - Headline figures.
  - A map with switchable layers: safe places, places that failed the rule, gaps, lakes with
    the burst corridor, and routes.
  - Hazard-profile chips; a click on the map shows the routes from that cell.
  - Tables: walking times, the busiest shelters, the lakes.
  - The route pack and the live ensemble.
- **Web wiring:** a Map / Command center switch in the area bar (`common.jsx`), kept in the
  address as `view=command` (`App.jsx`). Labels in `words.js` (en full; hi and mr headings).
- **`tests/test_command_view.py`:** 6 tests.
  - Only GET routes, and no alert or replay imports.
  - Notes say TEST.
  - The figures agree with the gaps endpoint.
  - The walking shares are ordered.
  - The countdown cells come in arrival order, and their people within 3 h match the lake
    table.
  - The cell lookup handles a point outside the pack.
  - The web view has no POST.
- **Docs:** `docs/command_center.md`, README, CLAUDE.md, ROADMAP row 41.

## Checked

- **Headless Chrome screenshots** of Mumbai, Sikkim and Uttarakhand (Hindi). All layers draw,
  given a few seconds for Mumbai's 920 places and the gaps.
- **Speed:** a Sikkim summary takes 0.8 s and a lake countdown 1.3 s.

## Limits

- **Translation:** Hindi and Marathi translate only the switch, the banner and the headings.
- **No alert state:** pending alerts are not on the public map.
- **Ensemble:** the chances are not drawn yet.

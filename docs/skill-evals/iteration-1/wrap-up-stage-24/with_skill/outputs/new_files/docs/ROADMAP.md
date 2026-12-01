# HazardLens roadmap

Stages 0-23 (the three-semester plan) are done; see README.md and docs/report_final.md.

| Stage | Title | Status |
|---|---|---|
| 24 | BMC waterlogging hotspots as a data source | built, awaiting OK ([note](stages/stage-24.md)) |
| 25 | Real SMS gateway for opted-in subscribers | planned |
| 26 | Hard negatives for the flood model from the hotspot list | planned; needs the real list first (see below) |

Stage notes: `docs/stages/stage-XX.md`, one per stage from Stage 24.

Stage 26 changed by Stage 24: the hotspot list has not been downloaded yet (the URL, the columns
and the licence are unchecked), so Stage 26 starts with one live download and the parser fixes
listed in `docs/stages/stage-24.md`. When the flood model reads hotspots, `Hotspot` moves into
`api/schemas.py` with a `SCHEMA_VERSION` bump.

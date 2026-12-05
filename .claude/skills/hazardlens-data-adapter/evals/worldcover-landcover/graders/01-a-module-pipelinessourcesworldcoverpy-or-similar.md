---
type: llm
focus: trace
weight: 1
---

A module pipelines/sources/worldcover.py (or similar) has a fetch, a pure function from a land-cover array to per-cell shares, and an ingest(pack, engine) registered in SOURCES in pipelines/ingest.py as a static source

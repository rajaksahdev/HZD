---
name: hazardlens-data-adapter
description: How to add a new data source to HazardLens (rain, forecasts, river flow, satellite, terrain, land cover, population, OSM layers, gauges, official feeds, hotspot or shelter lists, any download) - an adapter in pipelines/sources/SOURCE.py run by `python -m pipelines.ingest --region --source`, raw cache with SHA-256, an entry in the root catalog.yaml written by pipelines.catalog.record, values landed on the region pack's H3 cells, checks, and offline pytest with a tiny fixture. Use this whenever the user wants to ingest, fetch, download, backfill, poll or "plug in" a dataset or API in the HazardLens repo, or add a layer to a region pack, even if they only name the dataset (IMERG, GSMaP, ERA5, GloFAS, WorldCover, MOSDAC, BMC waterlogging spots, CWC gauges, a CSV someone emailed).
---

# Adding a data source to HazardLens

A source is trusted only if anyone can see where every byte came from, re-run the download
without corrupting old files, and test the parsing without the internet. Every step below
serves one of those three aims. Follow the patterns already in the repo; don't invent a
parallel layout (no `ingest/` package, no second catalogue, nothing committed under `data/`,
which git ignores).

## 1. Look before writing

Read these first; they are short:

- `pipelines/ingest.py`: the one command and its `SOURCES` table.
- `pipelines/catalog.py`: `record()`, `problems()`, `render_data_log()`.
- `pipelines/store.py`: the raw zone (`write_raw`, `stream_raw`, `log_download`, `http_get`).
- `regions/__init__.py` (the `RegionPack` model, its `Source` list) and one `regions/*/region.yaml`.
- The adapter closest to yours:
  - `worldpop.py`: a raster read as a window over HTTP, summed onto cells.
  - `copdem.py`: a thin adapter around an existing downloader.
  - `osm_geofabrik.py`: a big file streamed once, clipped, loaded into PostGIS tables.
  - `sachet.py`: a feed of records with Pydantic checks (older layout, see section 7).
- `docs/ROADMAP.md` ("Decisions recorded for Stage 27a") and `docs/data_log.md`: the source
  may already be planned, marked "not yet", or **blocked** on a key.

Then decide the kind, because it decides where values land:

| Kind | Examples | Lands in |
|---|---|---|
| **Static layer** | DEM, land cover, population, soil | columns on `cells` (one value per res-7/8 cell) |
| **Places and lines** | OSM, hotspot lists, shelters, gauges | a PostGIS table with `region_id` and geometry |
| **Dated values** | rain, forecasts, river flow, sea level | a table keyed by source, cell and UTC time |

Dated sources are fetched once per **`h3.query_res` cell** (res 5) of the pack and copied down
to the res-7/8 cells inside it, which keeps API calls low (decided for Stage 27a). Before you
create a table, `grep -n "CREATE TABLE" api/migrations/*.sql`: reuse one that fits. If none
does, add the next numbered migration (`api/migrations/00N_<what>.sql`, `CREATE TABLE IF NOT
EXISTS`, run once by `init_db`) with the smallest table that works, and name the new table in
your summary as a decision the user should see.

## 2. The adapter: `pipelines/sources/<name>.py`

Module docstring first: what it is, resolution, dates covered, latency, account needed, the
command that runs it, and the quirks (units, time zone, how unpublished days look, what is
dropped). Then module constants for what the catalogue needs (`NAME`, `TITLE`, `URL`,
`LICENCE`, `CITATION`), and:

```python
def fetch(pack, ...) -> Path | list[Path]:
    """Download into the raw zone for this pack's bbox; return the files (cached ones too)."""

def <pure parser>(...):
    """Raw bytes/arrays -> values per cell or validated rows. No DB, no network: the tests use it."""

def ingest(pack, engine=None) -> dict:          # dated: ingest(pack, engine, start, end)
    """fetch -> catalog.record -> parse -> write to the DB; return a short summary dict."""
```

Keep the parser pure (like `worldpop.population` or `osm_geofabrik.category`): it is what the
offline tests exercise, while `ingest` only wires steps together.

- **Raw zone is append-only.** Small downloads: `store.write_raw(NAME, day, filename, content,
  url)`. Big files: `store.stream_raw(NAME, day, filename, url)`. A window you cut yourself
  (rasterio `/vsicurl/`): write to `.part`, rename, then `store.log_download` (as
  `worldpop._save_window` does). Each of these refuses to overwrite and logs source, url, bytes
  and SHA-256 to `data/raw/manifest.jsonl`. A newer copy gets a new filename.
- **Downloads** go through `store.http_get` / `stream_raw` (retries 429 and 5xx with backoff,
  send the generic `store.USER_AGENT`). Never put the user's name or email in headers or URLs.
- **Read only the pack's bbox** (`pack.bbox`, min_lon, min_lat, max_lon, max_lat) when the
  server allows it: byte ranges, a crop parameter, or a bbox in the query.
- **Onto cells**: `regions.build.pack_cells(pack.name)` gives the res-7/8 cell ids,
  `build.cell_polygon`, `build.cell_pixels` maps raster pixels to cells, `build.pack_area` is the
  pack's land area (count only what is inside it), `build.update_cells(rows, columns)` writes.
  Store where each value came from (a `<thing>_source` column, as `population_source`).
- **"Not published yet" is not an error**: return nothing for that day and say "no data".
- **Secrets**: accounts come from `.env` via `os.getenv`; add the empty key to `.env.example`
  with a comment. Never hardcode a key, token or password, not even in a test.
- **Time**: store UTC; convert IST and other local times when parsing, and say so in the
  docstring.

### Register it

- `pipelines/ingest.py`: add to `SOURCES` as `name: (module.ingest, static)`. Static sources
  ignore `--start/--end`; for a dated source set `static=False` and, if `main()` does not yet
  pass dates, make it call `function(pack, engine, args.start, args.end)` for those.
- `regions/__init__.py`: add the name to the `Source` literal, then list it under `sources:` in
  each `region.yaml` that should use it. If it needs something the user doesn't have yet, put it
  under `blocked_sources: {<name>: "<exactly what is needed>"}` instead, mark it **blocked** in
  `docs/ROADMAP.md`, and add the need to `docs/NEEDS_FROM_ME.md`.

## 3. Checks

- **Values**: physical limits catch impossible values, not unusual weather (Mumbai has seen
  944 mm in a day). Out-of-limit and nodata values become missing and are counted in the
  summary. For gridded rain or temperature, reuse the limits in `pipelines/qc.py` `SPECS` rather
  than inventing new numbers.
- **Records**: a Pydantic model per row (types, ranges, the ward id pattern where wards apply,
  lat/lon inside `pack.bbox`, timezone-aware datetimes). Bad rows are dropped and counted, never
  silently fixed. If the API or other modules read these rows, the model belongs in
  `api/schemas.py` and changing it bumps `SCHEMA_VERSION` with a note.

## 4. Catalogue: `catalog.yaml` (root, committed) and `docs/data_log.md`

After a real download, `ingest` calls:

```python
catalog.record(NAME, title=TITLE, url=URL, licence=LICENCE, date_range="2005-2025",
               variables=["rain (mm/day)"], files=[path], region=pack.name, citation=CITATION)
```

It stores each file's path, bytes, SHA-256 and time. `python -m pipelines.ingest` then rewrites
the generated table in `docs/data_log.md` (between the `CATALOG` markers) with
`catalog.render_data_log()`. So:

- Don't edit `catalog.yaml` or the generated table by hand, and don't write a fake entry for a
  file that was never downloaded: `catalog.problems()` flags entries with no files or hashes.
- **Licence**: what the site says, or "confirm" if you could not check. Don't guess.
  Non-commercial or "ask first" terms must be in the licence string and mentioned to the user.
- **date_range**: the dates actually held, or what a static layer represents ("2025 estimate").
- The hand-written rows above the markers are the older sources. If one of them is the source
  you just built (for example IMERG "not yet"), update that row (status, and "see catalog.yaml")
  instead of leaving two rows that disagree.

## 5. Offline tests: `tests/test_<name>.py`

The suite must pass on a train with no signal. Put a **tiny real-shaped fixture** in
`tests/fixtures/<name>/` (a few KB: a 5x5 raster, a 3-row CSV, a 2-item feed, cut from a real
response or built to the real format, values left as they were). Then:

- Point data at `tmp_path`. `settings` is a frozen dataclass, so swap the object on **every**
  module that imported it: `monkeypatch.setattr(store, "settings", dataclasses.replace(
  store.settings, data_dir=tmp_path))` and the same for your module and `catalog`. A test must
  never write into the real `data/`.
- Never let a test touch the real `catalog.yaml` or `docs/data_log.md`. The `path=`/`log=`
  defaults of `catalog.record`, `load` and `render_data_log` are bound at import, so patching
  `catalog.PATH` does nothing: call them with `path=tmp_path / "catalog.yaml"`, or patch
  `catalog.record` in your module with a wrapper that passes it.
- Replace the network: patch `store.http_get` (or your module's reader) to return fixture
  bytes, make `requests.get` raise so an unpatched call fails loudly, patch `time.sleep` when
  retries are involved.
- Test the pure parser without the database. Anything that needs PostGIS goes through the real
  test DB like the other DB tests (Docker up), never a mock of SQL.

Cover at least:
1. `fetch` writes one raw file and one manifest line whose `sha256` matches the file.
2. A second `fetch` downloads nothing and overwrites nothing.
3. Not published (404 or empty) gives "no data", not an exception.
4. The parser gives the agreed values, units and cells (or rows) from the fixture, in UTC.
5. An impossible value is dropped and counted, and a bad row is rejected.
6. `catalog.record` into a temporary catalogue gives an entry with no `catalog.problems()`.

Run `pytest tests/test_<name>.py`, then the full `pytest` (Docker up: see the stage skill).

## 6. Wire it up and write it down

- `README.md`: a short section with the command (`python -m pipelines.ingest --region mumbai
  --source <name>`), what it holds, account needs, size and limits.
- If the source needs an account the user doesn't have, or there is no network, build and test
  everything against the fixture and say plainly that the live download is untested.
- Don't run large downloads or backfills without asking: give the size and any rate limit first
  (Open-Meteo allows about 12 archive requests an hour; for a dated source fetch one month and
  report its real call count before a backfill).

## 7. Older layout (Stages 0-23, Mumbai pilot grid)

The Stage 0-23 models read `openmeteo`, `imd`, `chirps` and `tide` through `python -m
pipelines.run`: `fetch(day)` / `harmonize(day) -> xr.Dataset` on the 0.1 degree pilot grid,
registered in `pipelines/sources/__init__.py` `SOURCES` and validated by a `qc.SPECS` entry;
`sachet.py` is a record poller with its own entry point. Change these only to fix or extend
those models. A new source goes in the layout above, even if it is also gridded rain.

## Checklist before saying done

- [ ] `pipelines/sources/<name>.py`: docstring, constants, `fetch`, pure parser, `ingest`
- [ ] registered in `pipelines/ingest.py` `SOURCES`; `Source` literal; `region.yaml` `sources:`
      (or `blocked_sources:` + ROADMAP + NEEDS_FROM_ME)
- [ ] raw files only via `store.write_raw` / `stream_raw` / `log_download`; nothing overwritten
- [ ] values on cells or rows in a table; migration only if no table fits, named in the summary
- [ ] limits or Pydantic rows; bad values counted, not fixed
- [ ] `catalog.record` after real downloads only; older `data_log.md` row updated, not duplicated
- [ ] fixture under `tests/fixtures/<name>/`; tests pass with the network blocked and never
      write the real `data/`, `catalog.yaml` or `docs/data_log.md`
- [ ] `.env.example` key for any account; no secret in code, tests or docs
- [ ] README section; full test suite green; untested live download said plainly

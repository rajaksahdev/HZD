---
name: hazardlens-data-adapter
description: How to add a new data source to HazardLens (rain, forecast, satellite, sea level, gauges, official feeds, hotspot lists, shelter lists, any download) - fetcher in pipelines/sources/SOURCE.py, raw cache with SHA-256 in the manifest, a row in docs/data_log.md, schema checks, and an offline pytest with a tiny fixture file. Use this whenever the user wants to ingest, fetch, download, backfill, poll or "plug in" a dataset or API in the HazardLens repo, even if they only name the dataset (IMERG, GSMaP, ERA5, MOSDAC, BMC waterlogging spots, CWC gauges, a CSV someone emailed).
---

# Adding a data source to HazardLens

A source is trusted only if anyone can see where every byte came from, re-run the download
without corrupting old files, and test the parsing without the internet. Every step below
serves one of those three aims. Follow the patterns already in the repo; don't invent a
parallel layout (no `ingest/` package, no catalog inside `data/`, which is gitignored).

## 1. Look before writing

- Read `pipelines/sources/__init__.py` (the contract), `pipelines/store.py` (raw zone,
  manifest, `http_get`), `pipelines/qc.py` (`SPECS`) and one similar source:
  `chirps.py` (raster crop), `openmeteo.py` (JSON API), `imd.py` (flaky server, retries),
  `sachet.py` (feed of records, not a grid).
- Check `docs/data_log.md`: the source may already have a row marked "not yet".
- Decide the kind:
  - **Gridded or time series** (rain, temperature, sea level): joins `SOURCES` and
    `pipelines.run`, lands on the 0.1 degree pilot grid in UTC.
  - **Records** (alerts, hotspot points, shelter lists, gauge stations): its own module with
    its own `python -m pipelines.sources.<name>` entry point, like `sachet.py`.

## 2. The fetcher: `pipelines/sources/<name>.py`

Module docstring first: what it is, resolution, latency, account needed, and the quirks
(units, time zone, how unpublished days look). Then:

```python
NAME = "<name>"                      # also the folder under data/raw/ and the SOURCES key

def fetch(day: date, force: bool = False) -> list[Path]:
    """Download into the raw zone. Return the new files ([] if already there or not published)."""

def harmonize(day: date) -> xr.Dataset | None:
    """Read raw files only, return data on the pilot grid (pipelines.grid) in UTC, or None."""
```

- **Raw zone is append-only.** Write with `store.write_raw(NAME, day, filename, content, url)`:
  it puts the file in `data/raw/<name>/YYYY/MM/DD/`, refuses to overwrite, writes via a
  `.part` file, and logs source, url, bytes, SHA-256 and time to `data/raw/manifest.jsonl`.
  If you must stream (rasterio `/vsicurl/`, large files), write to `.part`, rename, then call
  `store.log_download` yourself, as `chirps.py` does. A new copy of a past day gets a new
  filename (timestamp in it); `store.latest_raw` picks the newest.
- **Downloads** go through `store.http_get` (retries 429 and 5xx with backoff, gives up on
  other 4xx, sends the generic `store.USER_AGENT`). Never put the user's name or email in
  headers or URLs.
- **Crop at the source** to `settings.pilot_bbox` plus a margin when the server allows it.
- **"Not published yet" is not an error**: return `[]` from `fetch` and `None` from
  `harmonize`, so `pipelines.run` reports "no data".
- **Secrets**: accounts read from `.env` through `os.getenv` (add the empty key to
  `.env.example` with a comment). Never hardcode a key, token or password, not even in a
  test; tests use fake values.
- `harmonize` sets variable `units` and an `accumulation` or meaning attribute, and
  `ds.attrs = {"source": NAME, "raw_file": ..., "time_zone": "UTC"}`. Convert IST and other
  local times to UTC here, and say so.

Register a gridded source in `SOURCES` in `pipelines/sources/__init__.py`, and in
`pipelines.run.FORECAST_SOURCES` if it has future days.

## 3. Validation

- **Gridded**: add a `SourceSpec` to `qc.SPECS` (dims, steps per day, on_grid, and a `VarSpec`
  per variable with units and physical limits). Limits catch impossible values, not unusual
  weather: Mumbai has seen 944 mm in a day. `pipelines.run.process` then validates before
  anything reaches the clean zone.
- **Records**: a Pydantic model per row (types, ranges, `ward_id` pattern, lat/lon inside the
  pilot box, timezone-aware datetimes). Bad rows are dropped and counted, never silently
  fixed. If other modules will read these rows, the model belongs in `api/schemas.py`, and
  changing it means bumping `SCHEMA_VERSION` with a note on what changed.

## 4. Catalogue: `docs/data_log.md`

Add or update the row the day you first download:

| Source | Used for | Access | First accessed | Licence / terms | Citation | Stored at |

- **Access**: method and the base URL (and "account: X" if any).
- **Used for**: the purpose and the **date range** held (for example "rain 2005-2025").
- **Licence / terms**: what the site says, or "confirm" if you could not check. Don't guess a
  licence. Non-commercial or "ask first" terms must be visible here and mentioned to the user.
- **Stored at**: `data/raw/<name>/`.

## 5. Offline tests: `tests/test_<name>.py`

The test suite must pass on a train with no signal. Put a **tiny real-shaped fixture** in
`tests/fixtures/<name>/` (a few KB: a 3x3 crop, a 3-row CSV, a 2-item feed, cut from a real
response with values left as they were). Then:

- Point the data folder at `tmp_path`. `settings` is a frozen dataclass, so swap the object:
  `monkeypatch.setattr(store, "settings", dataclasses.replace(store.settings, data_dir=tmp_path))`
  (and the same on your module if it imports `settings`), or patch the module's own paths as
  `tests/test_imd_fetch.py` does. A test must never write into the real `data/`.
- Replace the network: `monkeypatch.setattr(store, "http_get", fake)` returning the fixture
  bytes, and make `requests.get` raise so an unpatched call fails loudly.
- Patch `time.sleep` when retries are involved.

Cover at least:
1. `fetch` writes one raw file and one manifest line whose `sha256` matches the file.
2. A second `fetch` downloads nothing and does not overwrite.
3. Not published (404 or empty) gives `[]` / `None`, not an exception.
4. `harmonize` gives the agreed variables, units, grid and UTC times; `qc.validate` passes.
5. An impossible value is masked (gridded) or the bad row rejected (records).

Run `pytest tests/test_<name>.py` and then the full `pytest` (Docker up: see the stage skill).

## 6. Wire it up and write it down

- `README.md`: a short section with the commands (`python -m pipelines.run --start ...
  --sources <name>`), what it holds, account needs and limits.
- If the source needs an account the user doesn't have yet, build and test everything
  against the fixture and say plainly that the live download is untested.
- Don't run large backfills without asking; mention the size and any rate limit
  (Open-Meteo allows about 12 archive requests an hour).

## Checklist before saying done

- [ ] `pipelines/sources/<name>.py` with docstring, `fetch`, `harmonize` (or a record poller)
- [ ] raw files only via `store.write_raw` / `store.log_download`; nothing overwritten
- [ ] `qc.SPECS` entry or Pydantic row model (+ `SCHEMA_VERSION` bump if shared)
- [ ] `docs/data_log.md` row with URL, date range, licence (or "confirm"), citation
- [ ] fixture under `tests/fixtures/<name>/`, tests pass with the network blocked
- [ ] `.env.example` key for any account; no secret in code, tests or docs
- [ ] README section; full test suite green

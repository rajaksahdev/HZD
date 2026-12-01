# Stage 24: BMC waterlogging hotspots as a data source
Date: 2026-12-01 · Status: built, awaiting OK

## What changed
- `pipelines/sources/bmc_hotspots.py` (new): a record source, polled on its own like
  `sachet.py`, not part of `pipelines.run`.
  - `fetch(day)` downloads the BMC hotspot CSV once per day through `store.http_get` and
    writes it unchanged with `store.write_raw` to
    `data/raw/bmc_hotspots/YYYY/MM/DD/hotspots-YYYYMMDD.csv`, with its SHA-256 in
    `data/raw/manifest.jsonl`. It returns `None` when today's copy is already there.
  - `parse(content)` checks each row with the `Hotspot` Pydantic model. Each row must have
    one of the 24 ward codes, a lat/lon inside `PILOT_BBOX`, and `times_flooded` of 0 or
    more. `last_flooded` is an optional date. Bad rows are dropped with one reason each,
    never fixed.
  - `python -m pipelines.sources.bmc_hotspots [--list]` prints the newest stored list by
    ward and the dropped rows.
- `tests/test_bmc_hotspots.py` and `tests/fixtures/bmc_hotspots/sample.csv` (new, 4 rows).
- `docs/data_log.md`: row for the BMC hotspot list (first access "not yet").
- `README.md`: Stage 24 section; layout updated. `docs/ROADMAP.md`: Stage 24 set to built.
- No change to `api/schemas.py` (`SCHEMA_VERSION` stays 1.6), the database, API, map or demo.
  `Hotspot` lives in the source module because nothing else reads it yet.
- No alert, signing, operator or secret code touched; no new package; no `.env` key (the
  list needs no account).

## How to run
```bash
python -m pipelines.sources.bmc_hotspots          # fetch today's list (once a day), then list it
python -m pipelines.sources.bmc_hotspots --list   # list the newest stored copy only
pytest tests/test_bmc_hotspots.py                 # offline, no Docker needed
```
No account. The URL in the module
(`portal.mcgm.gov.in/irj/go/km/docs/waterlogging_hotspots.csv`) has **not been downloaded
yet**, so the live fetch is untested.

## Tests
- `test_fetch_stores_raw_once_with_checksum`: the first fetch writes the file byte for byte
  with a manifest line whose `sha256` matches. A second fetch the same day downloads nothing
  and overwrites nothing. The network is blocked, and the data folder is `tmp_path`.
- `test_bad_rows_dropped_with_reason`: 3 good rows (F-S, H-W, K-W) are kept, and the Pune row
  (ward `Z`, outside the box) is dropped with a reason that names line 5.
- Suite on 2026-12-01, **with Docker not running**:
  - The 19 test files that don't use the database: **164 passed, 1 skipped in 32 s**. The skip
    is `test_e2e.py:105`, "no trained flood model", which needs a built demo.
  - The 9 database files (`test_alerts`, `test_assistant`, `test_console`, `test_delivery`,
    `test_feedback`, `test_official`, `test_render`, `test_reports`, `test_wards`; 130 tests)
    **were not run**. They need PostGIS and Redis. Stage 24 changes nothing they import.
  - Run the full `pytest` with `docker compose up -d db redis` before committing.
- `ruff check .` and `ruff format --check .`: clean. The module's first line was over 100
  characters, so it was shortened during wrap-up.

## Results
No numbers yet: the real list has not been downloaded. On the fixture, 3 of 4 rows are kept.

## Known limits
- **Live download untested.** The URL, the column names and the licence have not been checked
  against the real BMC file. The fixture was made by hand in the expected shape, so it
  is not a cut of a real response.
- **A short row stops the whole parse.** If a row has fewer fields than the header,
  `csv.DictReader` gives `None` and `row["ward"].strip()` raises `AttributeError`. `parse`
  catches only `ValidationError` and `KeyError`, so one bad row drops the whole list instead
  of being counted. Checked by hand, with no test for it yet.
- **The column `times_flooded_2025` is hard-coded.** A 2026 file with `times_flooded_2026`
  drops every row with `KeyError`.
- **Drop reasons are vague.** Only the first line of the Pydantic error is kept ("1
  validation error for Hotspot"), so the field and the cause are lost.
- **Gaps in the tests:**
  - The pilot-box check is never tested on its own. The fixture's bad row fails on its ward
    first, so the box check is never reached.
  - No test covers a 404 or an empty download. A 4xx raises from `http_get`, and an empty
    body would be stored as an empty raw file.
  - `main()` is not tested.
- **Ward list.** `WARDS` repeats the 24 codes that are already in `pipelines/labels.py` and
  `sachet.py`.
- **Not used anywhere yet.** No database table, API, map layer or demo step. Stage 26 is the
  first user.

## Next
- Before Stage 26: download the real list once. Then fix the column names and the
  `times_flooded_<year>` column, check the licence, and fill in the data log row.
- Catch the short-row crash, and keep the field name in drop reasons. Add tests for the box
  check, a 404 or empty response, and a short row.
- Stage 26 (hard negatives for the flood model): move `Hotspot` into `api/schemas.py`
  (bump `SCHEMA_VERSION` to 1.7) once the flood model reads it.

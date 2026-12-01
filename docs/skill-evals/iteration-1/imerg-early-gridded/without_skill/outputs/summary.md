# Final message (saved by the coordinator from the run's hand-back; the run's own file was not written)

Added IMERG Early Run daily rain (V07, 0.1 deg) as pipeline source `imerg_early`; tests pass. Not run against NASA (no network or Earthdata login; search and download faked in tests). Nothing committed.

How it works (new pipelines/sources/imerg_early.py, CHIRPS pattern):
- Finding the file: earthaccess search for GPM_3IMERGDE v07 for the UTC day; picks 3B-DAY-E.MS.MRG.3IMERG.YYYYMMDD-S000000-E235959.V07*.nc4, newest letter wins; none -> "no data"; unexpected link names -> error.
- Download: global ~30 MB file, cropped to pilot box + 1 deg margin, variables untouched, under data/raw/imerg_early/YYYY/MM/DD/, logged with checksum.
- Failures: retries x4 and deletes half files; 401/403 stops with an Earthdata setup message; an Earthdata login page is an error, not a saved file.
- Pilot grid: IMERG cells are half a cell off, so each pilot cell averages two IMERG cells; mm per UTC day; same checks as CHIRPS/IMD.
- Choices: fewer than 24 of 48 half-hours -> missing (count recorded); units not mm/day -> error, no conversion.

Without a login the scheduled run reports `imerg_early` as "skipped" (new result in pipelines/run.py); raw files on disk still processed; reads .env only, never prompts.

Tests: 21 new offline tests in tests/test_imerg_early.py with fake V07-shaped files. Full suite: 297 passed, 15 skipped, 2 failed (test_assistant.py, Hugging Face model download without network). Code-style checks pass.

When you set up the login: EARTHDATA_USERNAME/PASSWORD (or EARTHDATA_TOKEN) in .env; approve "NASA GESDISC DATA ARCHIVE" in the Earthdata profile; test one day with `python -m pipelines.run --start 2025-07-20 --sources imerg_early`; fill "First accessed" and confirm licence/citation in docs/data_log.md (DOI from memory, marked "(confirm)").

The first real download is also the first check of the V07 format written from memory (precipitation, precipitation_cnt, (lon, lat) order, mm/day); mismatches stop with a clear error.

Decision: a nowcast (pySTEPS) needs half-hourly maps (GPM_3IMERGHHE), not daily totals; daily is useful for checking and context. Key named `imerg_early` so a later Final Run source stays separate.

Files: pipelines/sources/imerg_early.py (new), tests/test_imerg_early.py (new), pipelines/sources/__init__.py, pipelines/qc.py, pipelines/run.py, pipelines/store.py, README.md, docs/data_log.md, .env.example.

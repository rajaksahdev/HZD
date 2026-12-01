Stage 24 (BMC waterlogging hotspots) is written up and ready for you to review. Nothing is committed, and the full test suite has **not** been run because Docker is down. The live download has never been tried, and I found a crash in `parse` that I did not fix (details below).

## Tests on 2026-12-01
| Check | Result |
|---|---|
| `tests/test_bmc_hotspots.py` | 2 passed, network blocked |
| The 19 test files that don't need the database | 164 passed, 1 skipped, in 32 s |
| The 9 database test files (130 tests) | **not run**: they need PostGIS and Redis |
| `ruff check .` and `ruff format --check .` | clean, after one fix (below) |

- **The skip:** `test_e2e.py:105` says "no trained flood model". It needs a built demo, so it was not caused by this stage.
- **The 9 database files:** `test_alerts`, `test_assistant`, `test_console`, `test_delivery`, `test_feedback`, `test_official`, `test_render`, `test_reports` and `test_wards`. Stage 24 changes nothing they import, but run the full suite before you commit:
  ```bash
  docker compose up -d db redis
  pytest -q
  ```

## Changes I made to the code
- **One lint fix:** the first docstring line of `pipelines/sources/bmc_hotspots.py` was 102 characters, and ruff flagged it (E501). I shortened it. Nothing else in the code or tests changed.

## Things to decide before committing (I did not change these)
1. **A short row crashes the whole parse.** When a CSV row has fewer fields than the header, `row["ward"].strip()` raises `AttributeError`. `parse` only catches `ValidationError` and `KeyError`, so one bad row loses the whole list instead of being dropped and counted. I checked this by hand. The fix is to add `AttributeError` to the `except`, or to use `(row.get("ward") or "")`, plus a test.
2. **The year is hard-coded.** The parser reads the column `times_flooded_2025`, so a 2026 file would drop every row with `KeyError`.
3. **Drop reasons are vague.** Only the first line of the Pydantic error is kept ("1 validation error for Hotspot"), so you can't see which field failed or why.
4. **Gaps in the tests:**
   - The pilot-box check is never tested on its own. The fixture's bad row has ward `Z`, so it fails before the box check runs.
   - No test covers a 404 or an empty download.
   - `main()` has no test.
5. **The live download has never been tried.** The URL, the column names and the licence are all unchecked. The fixture was made by hand, not cut from a real file. I added the data log row as "not yet" with the licence marked "confirm".

Items 1–3 are small changes. I can make them with tests now if you want them in this stage; otherwise they are listed under Next in the stage note.

## Docs
- **`docs/stages/stage-24.md` (new):** What changed, How to run, Tests, Results, Known limits and Next.
- **`docs/ROADMAP.md`:** Stage 24 is now "built, awaiting OK". I added a note to the Stage 26 row: it needs one real download first, and `Hotspot` should move into `api/schemas.py` with a `SCHEMA_VERSION` bump once the flood model reads it.
- **`README.md`:** a new "BMC waterlogging hotspots (Stage 24)" section, and the Layout now lists `bmc_hotspots.py`, `ROADMAP.md` and `stages/`.
- **`docs/data_log.md`:** a new row for the BMC hotspot list.

Things I left out on purpose:
- **No topic doc:** there are no results yet, so the stage note holds everything. Stage 26 can add one.
- **No demo step:** the URL is unchecked.
- **No `CLAUDE.md` change:** the repo doesn't have one.

## Safety
The change touches no alert, signing, operator approval or 2FA code, and adds no `.env` key or package. I scanned the new and changed files for tokens, passwords, emails and phone numbers and found none. `SCHEMA_VERSION` is unchanged at 1.6.

## Files for the commit
Folder: `C:\Users\Admin\AppData\Local\Temp\claude\cc5254d6410fc9c2\9ccd0d7d-548e-4fe1-99b5-de85a24a1b77\scratchpad\wt\wrap-up-stage-24-with_skill`

- `pipelines/sources/bmc_hotspots.py` (new; docstring line shortened)
- `tests/test_bmc_hotspots.py` (new)
- `tests/fixtures/bmc_hotspots/sample.csv` (new)
- `docs/stages/stage-24.md` (new)
- `docs/ROADMAP.md` (new: it was never committed, so it goes in with this stage)
- `README.md` (changed)
- `docs/data_log.md` (changed)

## Suggested commit, once you say OK and the full suite passes
```bash
git add pipelines/sources/bmc_hotspots.py tests/test_bmc_hotspots.py tests/fixtures/bmc_hotspots/sample.csv docs/stages/stage-24.md docs/ROADMAP.md README.md docs/data_log.md
git commit -m "Stage 24: BMC waterlogging hotspot list as a data source, stored with checksums, bad rows dropped"
```
After committing, put the hash into `docs/stages/stage-24.md` and `docs/ROADMAP.md`. I have not committed or pushed anything.

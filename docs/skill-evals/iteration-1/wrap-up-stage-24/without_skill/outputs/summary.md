# Stage 24 wrap-up: BMC waterlogging hotspots

Stage 24 is ready for you to review. Nothing is committed or staged.

## What I changed

**Code fixes** (`pipelines/sources/bmc_hotspots.py`)
1. **Line 1 was over 100 characters (E501).** The ruff pre-commit hook would have stopped the commit. I shortened the docstring's first line. It also serves as the `--help` description.
2. **A short CSV row crashed `parse()`.** A row like `WL-010` with no other fields gives `ward = None`, and `.strip()` then raised an AttributeError. That stopped the whole list from loading. Short rows are now dropped like any other bad row.
3. **Drop reasons didn't say why a row was dropped.** Every reason read `line 5: ValidationError: 1 validation error for Hotspot`. They now name the field and the cause, for example `line 5: ward_id: Value error, unknown ward 'Z'`. A missing column reads `missing column 'times_flooded_2025'`.

**Tests** (`tests/test_bmc_hotspots.py`)
- The existing test now checks the full reason text for the sample's bad row.
- New test `test_short_and_out_of_range_rows_dropped_not_fatal` covers a short row, a point outside the pilot box and a negative flood count. It also checks that a count of 0 is kept and that the reported line numbers are right.

**Docs**
- `README.md`: a new section, "BMC waterlogging hotspots (Stage 24)", covering the commands, source, storage, checks, what isn't used yet and limits. The Layout entry for `pipelines/` now lists `sources/bmc_hotspots.py`.
- `docs/data_log.md`: a new row for the BMC hotspot list. First accessed is "not yet" and licence is "confirm", in line with the other sources that haven't been checked.
- `docs/ROADMAP.md`: Stage 24 changed from "in progress" to "done".

## Checks (Docker not running)
- `tests/test_bmc_hotspots.py`: 3 passed, with no network.
- Full suite: 279 passed, 15 skipped, 2 failed.
  - The 2 failures are `test_assistant.py::test_advice_quotes_guidance_word_for_word` and `test_landslide_advice_falls_back_to_english`. Both need the multilingual-e5-small embedding model in `data/hf/`. This copy of the repo doesn't have it and there's no internet, so they have nothing to do with Stage 24.
  - The 15 skips are tests that need delivery keys or a trained flood model.
- `ruff check .` and `ruff format --check .` both pass.
- The test run created a `data/hf/` folder, which I deleted afterwards.

## Please check before committing
1. **The download address has never been tried.** `https://portal.mcgm.gov.in/irj/go/km/docs/waterlogging_hotspots.csv` couldn't be tested with no network, and Stage 12 noted that BMC doesn't publish its lists as open data. The tests only use the four-row fixture. If you have already downloaded from it, put the date in the data_log row in place of "not yet".
2. **The column name has the year in it.** The flood count is read from `times_flooded_2025`. A list for another season with a new column name will drop every row as "missing column". I left this alone because I don't know the real file's columns. The README lists it under Limits.
3. **`Hotspot` is defined in the source module, not in `api/schemas.py`.** The README rule says modules exchange the models in `api/schemas.py`. Nothing else uses `Hotspot` yet, but Stage 26 will. Moving it then means changing `SCHEMA_VERSION` (now 1.6), so I didn't do it here.
4. **I didn't add a demo step.** One would fetch from an address that hasn't been checked and could break `scripts.demo`. This matches the README's "No demo step".
5. **The memory note is out of date.** Your project memory says "current stage (15 built, awaiting commit)". It's now Stage 24, so you may want to update it.

## Files for the commit
```
 M README.md
 M docs/data_log.md
?? docs/ROADMAP.md
?? pipelines/sources/bmc_hotspots.py
?? tests/fixtures/bmc_hotspots/sample.csv
?? tests/test_bmc_hotspots.py
```

## Proposed commit message
```
Stage 24: BMC waterlogging hotspots as a data source

pipelines/sources/bmc_hotspots.py: the BMC disaster cell's list of waterlogging hotspots (ward, place, point, times flooded in 2025, last flooded), fetched at most once a day into data/raw/bmc_hotspots/ unchanged with its checksum in the manifest. Rows outside the 24 wards or the pilot box, with a negative count, or short are dropped and listed with line and reason. --list shows the latest list by ward. Not yet in the database, map or models (hard negatives: Stage 26). The download address is not yet tried; tests use a four-row fixture and no network. docs/ROADMAP.md (Stages 24-26), data log row. 296 tests.

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
```

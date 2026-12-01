The BMC waterlogging hotspot list is now a HazardLens data source. I built it from the sample because there's no internet here, so the download from the portal URL has never been tried. The new tests pass offline (27 of them), and nothing is committed.

## How to use it

```bash
python -m pipelines.sources.bmc_hotspots                         # download this season's list (at most once a day)
python -m pipelines.sources.bmc_hotspots --file bmc_hotspots_sample.csv   # store the copy BMC emailed
python -m pipelines.sources.bmc_hotspots --list                  # spots in the newest copy, and rejected rows
```

Other code gets the spots with `bmc_hotspots.load()`. Each spot also records which stored file it came from.

## What happens on each pull

- **Storage:** every distinct copy of the list is kept under `data/raw/bmc_hotspots/`. Nothing is ever overwritten, and each copy is logged with its SHA-256 checksum in `data/raw/manifest.jsonl`.
- **Unchanged list:** if the portal serves the same file again, nothing new is stored.
- **Not published:** a 404 or an empty answer counts as "no data", not an error.
- **Wrong page:** if the portal sends an HTML page (a login or error page) instead of the CSV, the run stops and nothing is stored.
- **Next season:** the year comes from the column name `times_flooded_2025`, so the 2026 file will be read without a code change.

## Checks on each row

Each row becomes a `WaterloggingSpot`. A row is dropped, with the reason listed, if any of these hold:

- the ward isn't one of the 24 BMC wards;
- the point is outside the pilot box;
- the flood count is negative or more than 366;
- the date can't be read, is after the season, or is in an earlier year even though the spot flooded this season;
- the spot ID is repeated, or the row has more fields than the header.

Bad rows are never fixed silently. The one change made is that a ward written "F/S" is read as "F-S", the same rule the ward loader uses.

## What the sample gives

7 spots kept and 1 rejected:

- **WL-008 is rejected.** It is "Swargate (wrong file)", ward "Z", at 18.50, 73.86. That's in Pune, so it fails both the ward check and the pilot-box check. You may want to tell BMC.
- **Andheri Subway (WL-004) disagrees with our labels.** BMC puts it in K-W; `labels/flood_events.csv` puts it in K-E. The subway sits on the boundary between the two. I kept BMC's ward and haven't checked any ward against the ward outlines, because that needs the database.
- **Kings Circle and Hindmata** are 200–500 m from where our labels put them.

## Things you need to decide or know

1. **Licence.** BMC hasn't said what we may do with the list, so `docs/data_log.md` says "confirm". Please ask them whether the spots can be shown publicly on the map before we do that.
2. **Shared schema change.** I added `WaterloggingSpot` to the shared schemas in `api/schemas.py` and bumped `SCHEMA_VERSION` from 1.6 to 1.7, because routes and report checks will read it later. Please tell the other coder.
3. **Routes still use the old spots.** "Later" sounded like a separate step, so `waterlogging_spots()` in `models/impact.py` still reads the 16 spots from the flood labels. Switching it to `bmc_hotspots.load()` is a small change when you want it.
4. **The sample isn't stored yet.** I didn't write it into `data/`. Run the `--file` command above if you want it held as the 2025 copy.
5. **The sample file itself.** `bmc_hotspots_sample.csv` is still in the repo root, uncommitted. The tests use their own 3-row copy (WL-001, WL-002, WL-008, values unchanged), so the root file can be left out of the commit.

## Tests

- `tests/test_bmc_hotspots.py`: 27 tests, all passing with the network blocked. They never touch the real `data/` folder.
- Full suite: 303 passed, 15 skipped and 2 failed, with no database. Both failures are in `tests/test_assistant.py` and happen because the multilingual-e5-small embedding model isn't downloaded in this checkout. They have nothing to do with this change.

## Files changed

- `pipelines/sources/bmc_hotspots.py` (new)
- `tests/test_bmc_hotspots.py` (new)
- `tests/fixtures/bmc_hotspots/hotspots_2025.csv` (new, 3 rows from the sample)
- `api/schemas.py` (`WaterloggingSpot`, the list of the 24 ward IDs, version 1.7)
- `docs/data_log.md` (new row)
- `README.md` (new section, and a line in the layout list)
- `pipelines/sources/__init__.py` (docstring mentions the new source)

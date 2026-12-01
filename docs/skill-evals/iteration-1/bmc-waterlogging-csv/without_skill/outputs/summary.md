I've added BMC's waterlogging hotspot list as a data source called `bmc_hotspots`. It runs on the sample: 7 of the 8 spots pass the checks. The Pune row (WL-008, Swargate) is rejected, as it should be. Nothing is committed yet.

## What it does
`pipelines/sources/bmc_hotspots.py` follows the same pattern as the other sources:

```bash
python -m pipelines.sources.bmc_hotspots                 # pull this season's list from the portal, once a year
python -m pipelines.sources.bmc_hotspots --file PATH     # import a copy BMC emailed (how the 2025 sample goes in)
python -m pipelines.sources.bmc_hotspots --check PATH    # check a file, store nothing
python -m pipelines.sources.bmc_hotspots --list          # seasons stored and spot counts
```

- **Storage:** the file goes into the raw zone unchanged (`data/raw/bmc_hotspots/...`) and is logged with its checksum in `manifest.jsonl`. Pulling the same file twice stores it once. The checked list is written to `data/processed/bmc_hotspots/<season>.csv`. Rejected rows and warnings go to `qc_log.jsonl`.
- **Season:** it is read from the `times_flooded_YYYY` column name, so next year's file will work even though that column gets renamed.
- **Rejected rows** (each with its reason):
  - the ward is not one of the 24
  - the point is outside the pilot area or outside every ward
  - the count is not a whole number
  - the date is not in the season or not YYYY-MM-DD
  - the spot id repeats, or the location is empty
- **Kept with a warning:** a point that falls in a different ward from the one BMC names. Spots on ward boundaries, like the railway subways, often do this. Both wards are kept: `ward_id` is BMC's, `ward_at_point` is the polygon's.
- **Refused downloads:** if the portal returns an HTML page (a login or error page) or a file without the expected columns, nothing is stored. Header spellings ("Spot ID", "Times Flooded 2025"), the byte-order mark Excel adds and Windows-1252 text are all handled.
- **For later use:** `bmc_hotspots.spots()` returns the newest season's list with lat/lon.

## Other changes
- **README:** new "BMC waterlogging hotspots" section, plus a line in Layout.
- **`docs/data_log.md`:** new row. Licence is marked "confirm" and the portal address is marked "not yet tried".
- **`tests/test_bmc_hotspots.py`:** 19 offline tests, all passing; ruff is clean.

The full suite gives 295 passed and 2 failed. Both failures are in `test_assistant.py`: they need the e5 embedding model in `data/hf/`, which this checkout doesn't have and can't download without internet. My change doesn't touch them.

## Needs your decision or a check
1. **Terms of use:** I couldn't find any for this list. Please ask BMC how we may use, store and show it. Until then, I'd keep `bmc_hotspots_sample.csv` out of git. It's still untracked in the repo root: import it with `--file`, then move or delete it. (`data/` is already gitignored.)
2. **Portal address:** I haven't tried it — no internet here. A link under `portal.mcgm.gov.in/irj/go/km/docs/` may need a login. If so, the pull is refused with a clear message, and `--file` works for copies BMC emails.
3. **Ward check on the sample:** this checkout has no ward file, so the in-ward check didn't run. Run `python -m scripts.load_wards`, then `--check bmc_hotspots_sample.csv`. Expect a possible warning on Andheri Subway: BMC says K-W, but our flood labels put Andheri subway in K-E.
4. **BMC's points don't match ours:** they are a few hundred metres from the points in `labels/flood_events.csv` (Hindmata about 290 m, King's Circle about 500 m). Routes and the report check both use a 250 m radius, so which point we use matters. I'd use BMC's points once they're wired in.
5. **Not wired in yet:** you said later, so routes (`models/impact.py`, `waterlogging_spots()`) and the report `known_spot` signal (`reports/intake.py`) still read only the flood labels. The likely next step is to merge `bmc_hotspots.spots()` into both.
6. **Not scheduled:** it's a once-a-year pull and isn't added to the hourly cron or the demo. A reminder after each monsoon (around October) would do.

Files are in `C:\Users\Admin\AppData\Local\Temp\claude\cc5254d6410fc9c2\9ccd0d7d-548e-4fe1-99b5-de85a24a1b77\scratchpad\wt\bmc-waterlogging-csv-without_skill`:
- `pipelines\sources\bmc_hotspots.py` (new)
- `tests\test_bmc_hotspots.py` (new)
- `README.md` (edited)
- `docs\data_log.md` (edited)

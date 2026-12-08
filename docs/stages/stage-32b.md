# Stage 32b: Upstream countdown

Date: 2026-12-07 · Status: done, committed 2026-12-08

Plan accepted on 2026-12-07 ("oki go with recommended"):
1. **Lake list:** Wang et al. 2020, falling back to Hi-MAG. Wang's host returned HTTP 600 and its
   terms could not be checked, so this stage uses **Hi-MAG**, CC BY 4.0 on Zenodo.
2. **Scope:** command line and card only; no map.
3. **Wave speed:** a fixed published range, not fitted.

## What changed

- **`pipelines/sources/himag.py`, new source `himag`.** It downloads the Hi-MAG zip once into
  the raw zone, checks Zenodo's MD5 and records it in `catalog.yaml`.
  - Each pack gets one row per lake (GL_ID): the outline of its largest year and the years seen.
    The output is `data/processed/himag/<pack>.geojson`.
  - Listed for the four hill packs in `region.yaml`, and in the `Source` literal.
  - `--source all` runs it only for packs that list it (`OPTIONAL` in `pipelines/ingest.py`).
- **`models/upstream.py`.**
  - **Start:** a lake's outlet, or a point snapped to the river.
  - **Path:** the D8 path down the pack terrain, with its distance along the river.
  - **Arrival:** at 10 m/s (earliest) and 2.5 m/s (latest).
  - **Corridor:** within 1 km of the path and at most 20 m above it, then per res-8 cell.
  - **Places:** OSM places in the corridor.
  - **Lake table:** people reachable within 1, 3 and 6 h for every lake of 0.1 km² or more.
  - Output is marked TEST, and the module imports nothing from alerts or evaluation.
- **`labels/upstream_starts.csv`.** Starts for the four events and one timed check, each with
  its source page and a quote.
- **`evaluation/upstream.py`.**
  - It replays the four events and writes `docs/model_cards/upstream_countdown.md`.
  - It runs on its own and inside `python -m evaluation --card all`.
  - The model-card index lists it as not fitted and not registered.
- **No schema or migration change.** Nothing reaches the alert engine.

## How to run

```bash
docker compose up -d db
python -m pipelines.ingest --region sikkim --source himag        # and nepal_bagmati, uttarakhand_alaknanda, himachal_kullu_mandi
python -m models.upstream --pack sikkim --lakes                  # 37 s Sikkim, 17 s Nepal, 10 s Uttarakhand, 6 s Kullu + Mandi
python -m models.upstream --pack sikkim --lake GL088195E27912N --at "2023-10-03 22:13" --places
python -m evaluation.upstream
```

## Tests

**`tests/test_upstream.py`, 20 tests, all on small synthetic terrain except the last two
groups:**
- **Path:** the D8 path follows the codes to the edge and stops at a pit or loop.
- **Distance:** it counts diagonals and latitude.
- **Arrival:** it equals distance divided by speed, and fast is never later than slow.
- **Fixed speeds:** the speeds are constants, and the module imports nothing from evaluation,
  alerts, delivery or the console.
- **Start points:** a point snaps to the river, but a point already on one stays put; a lake
  drains from its outlet.
- **Corridor:** it holds only ground at most 20 m above the river and no further than 1 km from
  it.
- **Cells and countdown:** cells take their earliest arrival, the countdown is marked TEST and
  ordered downstream, and a point outside the terrain is refused.
- **Events:** every event has a sourced start inside its pack, and Nepal uses Nepal time.
- **Scoring:** a reported time is checked against the window, and a coarse point counts only
  within its own accuracy.
- **Saved lake lists:** they stay inside their pack (4, one per pack).

**`tests/test_himag.py`, 5 tests, offline, on a zip built to Zenodo's layout in the Albers
projection:**
- lakes are kept inside the box, one row per lake, at their largest;
- an area with no lakes gives an empty table;
- `fetch` downloads once and logs the SHA-256;
- a file with the wrong MD5 is refused;
- `ingest` writes the pack file and a clean catalogue entry in a sandbox.

**Full suite:** 601 passed, 2 skipped (by design, Nepal) in 1 min 57 s. Ruff check is clean.
Format is clean except `tests/test_evaluation.py`, the known hook-versus-venv mismatch.

## Results (`docs/model_cards/upstream_countdown.md`)

| Event | Path | Corridor | People | Labelled points in the corridor |
|---|---|---|---|---|
| Kedarnath 2013 | 111.6 km | 131 cells | 35,135 | 2 of 2 (the lake; Rambara 12–48 min) |
| South Lhonak 2023 | 175.7 km | 281 cells | 52,395 | 2 of 2 (the lake; Chungthang 2.0–7.8 h) |
| Melamchi 2021 | 140.8 km | 174 cells | 21,106 | 1 of 9 (Bhumlu 2.1–8.3 h) |
| Rasuwagadhi 2025 | 150.3 km | 209 cells | 59,283 | 0 of 8 |

- **Timing:**
  - **Chungthang** was reported at 00:30. The window was 00:10 to 06:04, so it was inside. The
    implied front speed is 8.6 m/s over 70.7 km of D8 path.
  - **This is the only timed check found.** It shows the range is not wrong there; it doesn't
    show the range is good.
- **What it means:**
  - **Kedarnath** gets minutes: the town is 1 km below the lake.
  - **Chungthang and Bhumlu** get about two hours at worst.
  - Every rain rule left all four days green or yellow.
- **Misses:**
  - **Rasuwagadhi** has 0 of 8 labelled points in its corridor. Its BIPAD points are ward
    centres 7–9 km from the Bhote Kosi.
  - **The other off-corridor points** are floods and landslides elsewhere on the same stormy
    days.
- **Lakes with the most people within 3 h at the fast speed:**
  - in Kullu + Mandi, two lakes above the Beas, about 79,000 and 76,000 people each;
  - in Sikkim and Nepal Bagmati, up to about 52,000 each;
  - in Uttarakhand, about 35,000.

## Known limits

- **It does not predict a burst.** HazardLens has no lake sensors, no seismic feed and no
  upstream gauges, so someone must report the burst first.
- **One timed check.** Kedarnath, Melamchi and Rasuwagadhi have no arrival times on pages that
  could be opened.
- **Not a flood model.** There is no volume, attenuation or debris, and the corridor has a fixed
  width and height. D8 paths run about 10–15% longer than the river.
- **Hi-MAG gaps.** It stops in 2017 and misses Chorabari and the Tibetan lake behind Rasuwagadhi.
  Melamchi's start is one of four nearby lakes. A lake on a terrain edge has a 0 km path.
- **The lake table is not a danger ranking.** It counts people below each lake, not how likely
  the lake is to burst.

## Next

- **Stage 33:** ensemble uncertainty.
- **The countdown as an operator-approved TEST alert:** Stages 37 (alarm pipeline) and 41
  (command center).
- **Better speeds:** these need more timed arrivals, for example from SDMA or NDRRMA reports.
- **Live starts:** these need lake sensors or seismic feeds.

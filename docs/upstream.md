# Upstream countdown (Stage 32b)

Four floods stayed green under every rain rule (Stage 30): Kedarnath 2013, Melamchi 2021,
South Lhonak 2023 and Rasuwagadhi 2025. Their water came from upstream: a lake that burst, a
debris dam that gave way. HazardLens cannot see that happen. The countdown answers the next
question: **once a burst is known, when can the water reach each place below it?**

```bash
python -m pipelines.ingest --region sikkim --source himag      # Hi-MAG lakes for the pack (once)
python -m models.upstream --pack sikkim --lakes                # every lake >= 0.1 km2: who is below
python -m models.upstream --pack sikkim --lake GL088195E27912N --at "2023-10-03 22:13" --places
python -m models.upstream --pack nepal_bagmati --lat 28.27875 --lon 85.37808   # a river point
python -m evaluation.upstream                                  # docs/model_cards/upstream_countdown.md
```

Everything printed is **TEST**. Nothing here imports or feeds the alert engine. Turning a
countdown into an alert, with operator approval and 2FA, is later work (Stages 37 and 41).

## How it works (`models/upstream.py`)

| Step | What | Fixed value |
|---|---|---|
| Start | A Hi-MAG lake's outlet: the lake pixel, or one next to it, that drains most. Or a point, moved to the pixel draining most nearby unless it is already on a river | `SNAP_M` 300 m |
| Path | D8 flow directions of the pack's 30 m terrain (`pipelines/terrain.py`), followed downhill to the edge of the terrain | — |
| Arrival | Distance along the path at a fast and a slow front speed | `FAST_MS` 10 m/s, `SLOW_MS` 2.5 m/s |
| Corridor | Pixels within a set distance of the path and at most a set height above the nearest path pixel. A res-8 cell is in it if any of its pixels is, and takes its earliest arrival | `LATERAL_M` 1,000 m, `RISE_MAX_M` 20 m |

**Speeds.** The range is the spread of published outburst-flood front speeds, chosen before any
event was scored:
- 2.5 m/s modelled at Nyalam;
- 3.8 m/s mean in Ladakh;
- about 5.5 m/s observed at Gongbatongsha in 2016;
- close to 10 m/s for Lower Barun's 49 km in 1.4 h.

These are mostly model studies. Only one arrival time could be checked on a source page:
Chungthang 2023, which fell inside the window, with an implied speed of 8.6 m/s.

## Lakes (`pipelines/sources/himag.py`)

Hi-MAG is a 30 m Landsat dataset of annual lake outlines, 2008–2017, for all of High Mountain
Asia (Chen et al. 2021). It is on Zenodo record 4275164, a 58.7 MB zip under CC BY 4.0. The
MD5 is checked against Zenodo's.

Each pack gets every lake whose inside point is in its bounding box, from any of the ten years.
A lake keeps the outline from the year it was largest, and records the years it was seen and
the last year. The output is `data/processed/himag/<pack>.geojson`.

| Pack | Lakes | Of 0.1 km² or more |
|---|---|---|
| Sikkim | 459 | 95 |
| Nepal Bagmati | 140 | 23 |
| Uttarakhand | 77 | 8 |
| Kullu + Mandi | 63 | 4 |

The first choice, Wang et al. 2020 (High Mountain Asia lakes, 2018), was dropped: its host
returned HTTP 600, so its terms could not be checked.

## The four events (`labels/upstream_starts.csv`)

Each start and each timed check has the page it came from and a quote.

| Event | Start | Timed check |
|---|---|---|
| **Kedarnath 2013** | The hand-kept Chorabari point. The lake is in no Hi-MAG year. | None that could be opened |
| **South Lhonak 2023** | Hi-MAG lake GL088195E27912N at 22:13 IST | Chungthang at 00:30 IST |
| **Melamchi 2021** | GL085625E28117N, one of four small lakes at the head of the valley. ICIMOD gives no coordinates. | None |
| **Rasuwagadhi 2025** | The border crossing. The source lake, about 36 km north in Tibet, is outside the pack's terrain. | None |

The card scores what can be scored:
- the one timed arrival;
- the labelled points from the start day and the next day, and whether they fall in the
  corridor;
- the cost: corridor cells and people.

## Limits

- **It starts only after someone knows of the burst.** HazardLens has no lake sensors, no
  seismic feed and no upstream gauges.
- **It uses a speed range, not a flood model.** It has no volume, no attenuation and no debris.
  The corridor has a fixed width and height.
- **D8 paths run longer than the river.** Chungthang is 70.7 km along the path; the modelling
  paper puts it at 62 km by river.
- **Hi-MAG is incomplete.** It stops in 2017 and misses small or short-lived lakes. A lake at the
  edge of a pack's terrain drains straight out of it, so its path is 0 km.
- **BIPAD points are coarse.** Each is the centre of the ward an incident was reported in, often
  kilometres up the hillside from the river. That is why Rasuwagadhi has 0 of 8 labelled points
  in its corridor.

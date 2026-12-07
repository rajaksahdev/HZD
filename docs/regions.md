# Region packs and the H3 grid (Stage 26)

HazardLens no longer has to mean "24 Mumbai wards". A **region pack** (`regions/<name>/region.yaml`)
says where it works, and every place in a pack is an **H3 cell** (Uber's hexagonal grid) at two
sizes: res 8 (about 0.74 km², edge about 460 m) and res 7 (about 5.2 km²). Mumbai's wards stay as
an admin layer mapped onto the cells, so nothing that uses `ward_id` changes.

## Commands

```bash
python -m regions.build --fetch                        # district boundaries (DataMeet), once
python -m regions.build --region mumbai                # cells, admin units, shares, elevation
python -m regions.build --region uttarakhand_alaknanda # downloads its DEM window the first time
python -m regions.build --list                         # cells per pack and resolution
```

## The two packs (built 2026-12-01)

| Pack | Area polygons | Res-8 cells | Res-7 cells | Land | Build |
|---|---|---|---|---|---|
| `mumbai` | the 24 BMC wards | 789 | 137 | 459 km² | 2 s (DEM already on disk) |
| `uttarakhand_alaknanda` | Chamoli + Rudraprayag | 12,751 | 1,910 | 9,685 km² (districts: 9,672) | 60 s, 68 MB DEM download |

Event packs (Stage 29b, built 2026-12-05): places of past disasters, for replays.

| Pack | Area polygons | Res-8 cells | Res-7 cells | Land | Query cells | Events kept by hand |
|---|---|---|---|---|---|---|
| `wayanad` | Wayanad district | 3,063 | 479 | 2,138 km² (district 2,143) | 18 | 30 Jul 2024 Mundakkai, Chooralmala |
| `sikkim` | all four 2011 districts | 9,803 | 1,469 | 7,146 km² (districts 7,225) | 43 | 3-4 Oct 2023 South Lhonak lake, Chungthang |
| `himachal_kullu_mandi` | Kullu + Mandi | 12,122 | 1,802 | 9,474 km² (districts 9,489) | 51 | 9 Jul 2023 Beas (Mandi, Kullu); 30 Jun 2025 Seraj, Gohar |

Their HAND, OSM and population came with `python -m pipelines.ingest --source all` (DEM 24, 55
and 83 MB; OSM zones southern 561 MB, north-eastern 110 MB, northern 226 MB). People
(WorldPop 2025): 797,847, 715,020 and 1,510,458. Sikkim is thin in OSM: 20 hospitals and 29
schools. Languages: Malayalam and Nepali have no templates yet, so Wayanad lists `en` and
Sikkim `en, hi`. Geofabrik moved its zone files into folders (`india/<zone>/`); the adapter
already used that path.

Uttarakhand cells: 10,301 res-8 in Chamoli, 2,450 in Rudraprayag; elevation 594–7,804 m (Nanda
Devi is 7,816 m), mean slope 31°. Mumbai: elevation 0–488 m, mean slope 5° (a surface model:
buildings count as terrain).

## What a pack holds (PostGIS, `api/migrations/001_regions_cells.sql`)

- `regions`: id, title, bbox, the SHA-256 of the `region.yaml` that was loaded.
- `cells`: every cell once (res 7 or 8, a res-8 cell's res-7 parent), hexagon, centre, area,
  `land_share` (share inside the pack's area polygons), Census 2011 state and district codes,
  LGD codes only where a pack gives one (`lgd_verified` says whether it was checked), and
  Copernicus GLO-30 statistics over the part of the cell inside the area: min, mean, max,
  10th and 90th percentile elevation, mean slope.
- `region_cells`: which cells belong to which pack.
- `admin_units`: the pack's admin layers (Mumbai: `ward` and `district`; Uttarakhand:
  `district`), keyed by pack, layer and unit.
- `cell_admin`: the share of each cell's area inside each unit, computed on the sphere in
  PostGIS; exactly one primary unit (largest share) per cell and layer.

## Rules

- **Cover:** a pack's res-8 cells are all cells whose hexagon *touches* its area polygons
  ("overlap"), so coastal and border cells are partly outside; `land_share` says how much.
- **Res 7 is the parent of res 8.** H3 cells don't nest exactly: near a res-7 edge, the res-7
  cell that contains a point can differ from the parent of the point's res-8 cell. HazardLens
  always takes **the parent of the point's res-8 cell**, on the server and (Stage 38) on phones.
- **Weather queries** use one point per res-5 cell (`h3.query_res: 5`), copied down to res 7
  and 8 (Stage 27a).

## Sources and limits

- District polygons: DataMeet's Census 2011 district map (CC BY 2.5 IN). Chamoli's northern edge
  is an international border; cells there follow the line drawn in that file, which is not an
  authoritative boundary.
- **LGD codes:** the Local Government Directory serves its lists only behind a captcha, so none
  were downloaded. Mumbai's 482 and 483 come from SACHET's numbering (Stage 14) and are marked
  unverified; Chamoli and Rudraprayag have none yet; no state LGD code is stored. Census 2011
  codes are stored for all four districts. See `docs/NEEDS_FROM_ME.md`.
- Elevation is Copernicus GLO-30, a surface model: buildings and trees are included. Mumbai
  reuses the Stage 3 file `data/raw/dem/copdem30_mumbai.tif`.
- A few cells have no elevation (Mumbai 5 of 789 res-8: slivers whose land part holds no pixel
  centre) or no district (Mumbai 11 cells on the shore outside DataMeet's district outline).
- Not in this stage: risk outputs and alerts keyed by cell (`cell_risk`, cell lists in signed
  alerts) come with the stages that first need them (29, 31, 38); Himachal, Sikkim and Wayanad
  packs came with Stage 29b.

## Nepal: Bagmati hills (Stage 30b)

`regions/nepal_bagmati/`: eight hill districts around Kathmandu (Rasuwa, Sindhupalchok, Nuwakot,
Dhading, Kathmandu, Lalitpur, Bhaktapur, Kavrepalanchok), about 9,160 km2, 55 weather query
cells. The first pack outside India, so a pack now has a `country` (ISO3, default IND):
- districts come from geoBoundaries gbOpen ADM2 for Nepal (Public Domain, the 75 districts of
  2006; snapshot URL pinned in `regions/boundaries.py`), named by `boundary_name`; unit ids are
  short (`NP-Rasuwa`), and no Census or LGD code is stored;
- OpenStreetMap from Geofabrik's Nepal extract (`geofabrik_zone: nepal`), population from
  WorldPop's Nepal file (same release and method as India's);
- **no IMD**: its grid stops at India's border, and `imd_cells` now refuses a pack outside
  India rather than take the nearest Indian grid point. Rain is ERA5 (monsoons 2015-2025
  loaded) and, once an Earthdata login exists, NASA IMERG (`pipelines/sources/imerg.py`);
- research and replay only: `api/regions_view.py` keeps it out of `LIVE`, and its area page
  names DHM and NDRRMA as the official warning sources and Nepal's emergency numbers.
Days are IST days as in every pack (Nepal is 15 minutes ahead); BIPAD dates are kept as given.


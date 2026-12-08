# Hazard-aware routing and signed route packs (Stage 35)

Every populated res-8 cell gets a walking route by road to its nearest safe shelter and nearest
safe hospital (Stage 34). There is one route per hazard profile. Each region pack is exported as
one signed file that a phone can keep and check offline (Stage 39 shows it on a map).

```bash
docker compose up -d db
python -m models.safe_places --all         # Stage 34 first
python -m models.routing --pack mumbai     # or --all: network, routes per profile, store
python -m alerts.pack_keys --new           # once: the route pack key (never the alert key)
python -m models.route_pack --pack mumbai  # build, sign, register the next pack
python -m models.route_pack --check data/processed/route_packs/mumbai_1.json.gz
curl "localhost:8010/v1/regions/mumbai/cells/<cell_id>/routes?profile=flood"
curl -o mumbai.json.gz "localhost:8010/v1/regions/mumbai/route-pack"
curl "localhost:8010/v1/pack-keys"
```

**Decision support, not an evacuation order.** Routes and packs never reach the alert engine.

## The network

- **Roads:** the pack's OSM roads (Stage 27b), as a walking network.
  - **Left out:** motorways, roads under construction and proposed roads.
  - **Kept:** everything else, footpaths and steps included.
  - **Both directions,** because people on foot ignore one-way signs.
  - **Junctions:** roads join where OSM ways share a node.
- **Pieces:** straight pieces longer than 50 m are split, so each piece is judged on its own
  terrain.
- **Islands:** road islands of fewer than 200 nodes are not used as start or end points.
- **Size:** Mumbai is about 0.67 M nodes and Nepal Bagmati about 3 M; a pack takes 20 s to a
  few minutes.

## Profiles (accepted 2026-12-08)

Routes are built ahead of time, one set per profile, so a phone needs no connection. An alert
only has to say which profile applies.

| Profile | Packs | A road piece is flagged when its midpoint is |
|---|---|---|
| `none` | all | never |
| `flood` | flood or glof | less than 3 m above the nearest drainage (HAND), or inside a glacial-lake corridor (Stage 32b) |
| `landslide` | landslide | on a slope of 25° or more, or below ground of 25° or more within 100 m |

- **These limits are looser than for shelters** (5 m, 15°), because roads have to connect.
- **A flagged piece costs 1,000 times its walking time,** so a route avoids flagged road
  wherever any other way exists.
- **Where no other way exists,** the route takes the least exposed way. It records the metres it
  spends on flagged road (`flagged_m`), rather than leaving people without a route.
  - **Typical case:** someone who lives on low ground must cross low ground to leave it.

## Walking time

- **Formula:** Tobler's hiking function, 6·exp(−3.5·|grade + 0.05|) km/h. That is about 5 km/h
  on the flat, 6 km/h on a gentle descent, and slower uphill and on steep descents.
- **Heights:**
  - they are interpolated between the 30 m DEM's pixel centres;
  - each grade is measured over at least one pixel (30 m);
  - otherwise a 2 m piece of road could "climb" 10 m where it crosses a pixel edge, and walking
    speeds collapse (found and fixed during the build; a test now guards it).
- **Who it fits:** healthy hikers. Older people, children and people carrying loads are slower.

## Destinations

- **shelter:** the nearest safe shelter by walking time.
- **hospital:** the nearest safe hospital.
- **least_exposed:** added when the nearest safe shelter is more than 60 minutes away or
  unreachable, and only if it is quicker to reach.
  - It goes to the nearest place that passes the flood and road checks but **not** the
    landslide rule.
  - It is **never called safe:** the pack marks the place `safe: false` and says so in its note.

## Signed route packs

A pack is gzip JSON, format `hazardlens.route_pack` version 1. It holds:
- `places`: every place a route ends at;
- `lines`: route fragments [encoded polyline (about 1 m), next fragment, vertex].
  - Routes of one search share their ends, so each fragment runs until it meets an earlier
    route, then continues at that fragment's vertex (-1: it ends at the place).
  - `models.route_pack.unroll` rebuilds a whole line, as the phone will.
- `cells`: per cell and profile, rows of [kind, place, road km, minutes, flagged metres, line];
- `region`, `sequence`, `created_at`, `expires_at` (30 days later, accepted 2026-12-08);
- `key_id` and an Ed25519 `signature` over the canonical JSON of the rest (the same canonical
  form as alerts).

**The key (decision of 2026-12-01: never the alert key):**
- **Storage:** `secrets/pack_key.pem` (`PACK_SIGNING_KEY_PATH`). Its public half goes in the
  `pack_keys` table, never in `alert_keys`.
- **Name:** key ids start with `hzp-`; alert keys start with `hzd-`.
- **Guards:** `alerts/pack_keys.py` refuses the alert key's path, and refuses a file that holds
  the alert key.
- **The API never opens it:** `api/routes_view.py` imports nothing from `alerts`. It serves the
  signed files and the public keys.

**What a phone checks** (`models.route_pack.check`), keeping the pack it has on any failure:
- the format and its version;
- the key is a pack key the phone ships (`hzp-`);
- the signature;
- the pack has not expired;
- its sequence is newer than the pack it holds.

**Signed with the wrong key:**
- a pack signed with the alert key is refused ("unknown key"), even if a phone listed the alert
  key too;
- an alert signed with the pack key is refused by the alert check (Stage 21 relay), because its
  key id is not an alert key.

## Results (2026-12-08)

Share of people (WorldPop/HRSL, Stage 27b) within a walk of a **safe** shelter, per profile;
"≤ 60 min, any" also counts a least exposed place. "Crosses" = people whose safe-shelter route
still runs on flagged road (mostly the first stretch out of low or steep ground).

| Pack | Profile | ≤ 30 min | ≤ 60 min | ≤ 60 min, any | Crosses | Median walk (min) | Pack size |
|---|---|---|---|---|---|---|---|
| Mumbai | none | 93% | 99% | 99% | — | 15 | 97 KB |
| | flood | 80% | 95% | 95% | 49% | 19 | |
| | landslide | 93% | 99% | 99% | 2% | 15 | |
| Wayanad | none | 80% | 96% | 99% | — | 26 | 362 KB |
| | flood | 67% | 88% | 92% | 29% | 33 | |
| | landslide | 76% | 92% | 96% | 15% | 27 | |
| Nepal Bagmati | none | 76% | 82% | 98% | — | 105 | 2.3 MB |
| | flood | 72% | 78% | 96% | 36% | 146 | |
| | landslide | 75% | 81% | 98% | 35% | 111 | |
| Kullu + Mandi | none | 7% | 14% | 21% | — | 535 | 1.5 MB |
| | flood | 6% | 10% | 17% | 92% | 980 | |
| | landslide | 6% | 12% | 19% | 90% | 569 | |
| Sikkim | none | 0% | 1% | 15% | — | 896 | 0.5 MB |
| | flood | 0% | 1% | 14% | 79% | 1,506 | |
| | landslide | 0% | 1% | 15% | 100% | 936 | |
| Uttarakhand | none | 0% | 0% | 2% | — | 2,898 | 1.0 MB |
| | flood | 0% | 0% | 2% | 100% | 8,378 | |
| | landslide | 0% | 0% | 2% | 100% | 2,911 | |

**What it shows**

- **Cities and foothills.** Most people can walk to a safe shelter within the hour, even when
  the profile avoids flood or landslide roads. Avoiding low roads costs Mumbai 4 minutes at the
  median.
- **Mumbai's flood profile.** Half the people still cross some low road. They live on low
  ground, and there is no way out of it that stays above 3 m.
- **The Himalayan packs.** The routes mostly show the gap: almost no safe place and few
  candidates in OSM.
  - The median walk to the one safe shelter is 15 hours (Sikkim) to 2 days (Uttarakhand).
  - Least exposed places bring only 2–21% within an hour.
  - Official shelter lists (NEEDS_FROM_ME item 12) would change these results the most.
- **Pack size.** Storing shared stretches once (fragments) cut Uttarakhand's pack from 57 MB to
  1.0 MB, and Kullu + Mandi's from 8.5 MB to 1.5 MB.

## Known limits

- **OSM roads:** missing footpaths make some walks long, and a missing link can cut a valley
  off. Islands under 200 nodes are skipped.
- **Terrain:** HAND and slope come from a 30 m surface model (towers and trees included). A road
  on an embankment or a bridge reads as the ground under it.
- **Fixed profiles:** they avoid every road that could be hazardous, not the roads hazardous
  today. Per-run routes were not chosen: they would mean rebuilding and re-sending packs for
  every run.
- **Capacity:** people are not spread over shelters by capacity. Everyone goes to the nearest
  one, and `people_nearest` (Stage 34) shows where that overloads a place.
- **Signatures:** a pack's signature proves who made it, not that its roads are open today.

# What HazardLens needs from you

Each item below is something only you can supply. A stage that reaches an item you haven't
supplied yet puts it behind config, is marked **blocked** in `docs/ROADMAP.md`, and finishes
everything else. The "how" steps are from what we knew on 2026-12-01; each is checked again when
its stage starts. Nothing secret goes into git: keys go in `.env` or `secrets/`.

| # | Item | Stage | What exactly | How to get it | Where it goes | Status |
|---|---|---|---|---|---|---|
| 1 | EWDS API key | 27 (confirmed missing from `.env` on 2026-12-01) | A personal API key for the Copernicus Early Warning Data Store, for GloFAS river discharge | Register at ewds.climate.copernicus.eu, accept the GloFAS dataset licence on its page, copy the key from your profile | `.env` as `EWDS_API_KEY` (empty line already planned in `.env.example`) | open |
| 2 | GSI landslide inventory | 28, 32 | The landslide inventory for Maharashtra (MMR, Raigad) and Uttarakhand (Chamoli, Rudraprayag), as shapefile, GeoPackage or GeoJSON | Log in at bhukosh.gsi.gov.in, open the landslide inventory layer, export the districts | `data/manual/gsi/` (gitignored) | open |
| 3 | GSI susceptibility zonation | 32 | The landslide susceptibility zones for Chamoli and Rudraprayag | Same portal: the national landslide susceptibility map layer, exported for the two districts | `data/manual/gsi/` | open |
| 4 | COOLR export link | 28 | NASA's Cooperative Open Online Landslide Repository export, if you can find a working link | NASA's old landslide data page returns 404; if you have a link, send it | a message to me | optional: the NASA Global Landslide Catalog export already in the repo is used otherwise |
| 5 | OK to install the Android SDK | 36 | About 1–1.5 GB in `%LOCALAPPDATA%\Android\Sdk`, so the app can be built and tested on this machine | Say "OK" | — | done: OK given and installed on 2026-12-08 (`docs/android.md`) |
| 6 | Firebase project | 37, 38, 40 | `google-services.json` for the Android app (package `org.hazardlens.app`) and a service-account key for the server | console.firebase.google.com → new project → add an Android app → download `google-services.json`; Project settings → Service accounts → Generate new private key | `google-services.json`: given to CI as a secret, not committed. Key: `secrets/`, path in `.env` | open (waiting: Stages 37 and 38 built (secrets/fcm.json + android/app/google-services.json)) |
| 7 | Two Android phones | 37, 39, 43 | Your 2 phones (a 2 GB RAM one if you have it) with Developer options and USB debugging on | Settings → About phone → tap Build number 7 times; Developer options → USB debugging | connected by USB when the stage runs | open (waiting: checklists in docs/alarm.md (37), docs/targeting.md (38) and docs/escape_map.md (39)) |
| 8 | Inbound SMS number | 40 | A virtual number that can receive SMS and forward them to a webhook | From an SMS provider (MSG91 or another); the account is yours | provider key in `.env`, number in the region pack config | open |
| 9 | Team names and institution | 43 | For the poster's `[Team names · Institution]` | — | a message to me | open |
| 10 | Native-speaker review of Hindi and Marathi | before any live alert | A native speaker checks the alert templates and UI words | Sheets in `docs/review/hi.md` and `mr.md` | their changes, then `python -m alerts.render --sign-off LANG --reviewer NAME` | open since Stage 16 |
| 11 | NDMA permission | before the repo is made public | NDMA's OK to reproduce its guidance text in the assistant | The draft email is in `docs/assistant.md` | — | open since Stage 17 (keep the repo private) |
| 12 | Official shelter lists | 34 | BMC, SDMA or NDRRMA shelter lists: name, lat, lon and, if known, capacity | Ask the disaster cells | `data/raw/shelters/<pack>.csv` with columns `name,lat,lon,capacity`, then `python -m models.safe_places --pack <pack>` | optional (Stage 34 built without them): OSM candidates are used; Mumbai's known OSM capacity is about 211,000 people for 13.2 million |
| 13 | Verified LGD codes | 26 (stored without them), 28 | The LGD district codes of Mumbai, Mumbai Suburban, Chamoli and Rudraprayag, and the state codes of Maharashtra and Uttarakhand. Mumbai's 482/483 are inferred from SACHET, not verified | lgdirectory.gov.in → "LGD Codes of Districts" (needs the captcha typed by a person); or an LGD-coded file you trust | `regions/<pack>/region.yaml` (`lgd`, `lgd_verified: true`) | optional: Census 2011 codes are stored meanwhile |
| 14 | NASA Earthdata login | 30b (IMERG rain; then 31, 32) | A free NASA Earthdata account, for GPM IMERG satellite rain (10 km, daily, worldwide, 2000 on). It is the only rain HazardLens can get for Nepal besides ERA5, and ERA5 under-counts extreme days (Stage 30) | Register at urs.earthdata.nasa.gov; Profile → Generate Token; no dataset approval is needed for GES DISC data | `.env` as `EARTHDATA_TOKEN` (or `EARTHDATA_USERNAME` + `EARTHDATA_PASSWORD`); then `python -m pipelines.ingest --region nepal_bagmati --source imerg --start ... --end ...` | open (adapter built and tested offline in 30b) |

## Not needed

- ~~Earthdata (NASA)~~: moved to item 14 in Stage 30b. Stage 30 showed ERA5 misses most
  extreme days, and IMD has no rain for Nepal.

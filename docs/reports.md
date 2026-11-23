# Citizen reports (Stage 19)

Plan: "Form with photo, location, water level and a 'no flooding here' button; file size and type
limits; metadata stripped; validation score." Done when: "Reports stored and scored."

**Status: met.** On the map, "Report what you see" sends a report in English, Hindi or Marathi.
Checked in a real Chrome in Marathi:
- a flooding report at knee height in Dadar, with a photo carrying GPS position and camera name;
- saved for ward G/N and scored 0.50;
- the stored photo has no metadata at all.

The demo stores and scores four TEST reports every run.

## The form

- **Where:** the phone's position ("Use my location") or the point last clicked on the map.
- **What:** "Flooding here" or "No flooding here". With flooding: the water level as ankle,
  knee, waist or above waist (10, 45, 90, 120 cm), a photo and a note, all optional.
- **Device token:** a random token kept in the browser. It limits how many reports one device
  sends, and is not tied to a person.

API: `POST /v1/reports` (form fields `lat`, `lon`, `flooding`, `water_level_cm`, `note`,
`observed_at`, `lang`, file `photo`; header `X-Device-Token`) and `GET /v1/reports?hours=` (GeoJSON
for the map).

## Checks on every report (reports/intake.py)

- **Place:** inside one of the 24 wards, found in PostGIS. Stored to 4 decimals (about 11 m);
  the public list rounds to 3 (about 100 m).
- **Time:** in the last 48 hours, not in the future.
- **Content:**
  - the water level must be from 0 to 300 cm, and none on a no-flooding report;
  - the note is at most 500 characters;
  - the language is en, hi or mr.
- **Rate limit:** 5 reports an hour and 20 a day per device, counted by a keyed hash of the
  device token (`CONTACT_PEPPER`), not by IP address.

## Photos (reports/photos.py)

- **Size:** at most 5 MB; the API reads one byte more than that, so it never takes in a bigger
  upload.
- **Type:** only JPEG, PNG or WebP, decided from the file's own first bytes. The browser's
  claimed type and the file name are ignored, and a file whose contents do not match its
  header is refused.
- **Pixels:** at most 40 megapixels, checked before decoding, so a "decompression bomb" is
  refused without being opened.
- **Metadata removed:** the photo is turned upright from its EXIF orientation, shrunk to at
  most 1600 px, and written as a new JPEG from its pixels alone. This drops every metadata
  block: EXIF (GPS position, time, camera make and serial), XMP, IPTC and ICC.
  - Test: a photo with GPS and a camera name comes out with zero EXIF tags and no trace of the
    camera name.
- **Storage:** photos are named by the hash of their content (`data/reports/photos/`). They are
  never served by the public API, and are deleted after 90 days (`--purge-photos`).

## The validation score

A number from 0 to 1 that helps a person decide which reports to check first. It does not make
a report true.

| Signal | Weight | Value |
|---|---|---|
| model | 0.30 | The HazardLens flood run for that ward and time: p for a flooding report, 1 - p for no flooding; 0.5 without a run |
| nearby | 0.25 | Other devices within 500 m and 3 hours: (1 + agree) / (2 + agree + disagree), one vote per device |
| known_spot | 0.15 | Flooding within 250 m of a place in `labels/flood_events.csv`: 1, else 0.4; no flooding: 0.5 |
| evidence | 0.15 | Flooding: photo 0.5, a level from 5 to 150 cm 0.3, a note 0.2; a level over 200 cm counts against. No flooding: 0.5, 1 with a photo |
| timely | 0.15 | Sent within 1 h of the time it describes: 1; 6 h: 0.7; 24 h: 0.4; later: 0.1 |

Each report keeps its signals with their reasons (`score_parts`), so a reviewer sees why it
scored what it did. `--rescore` scores pending reports again once more reports nearby have
arrived.

The weights are a reasoned starting point, **not fitted**: no reviewed reports exist yet to fit
them on. Stage 20 can fit them once enough reports have been validated or rejected.

**From the demo**, on a dry November day:
- Colaba's "no flooding" scores 0.71, because it agrees with the forecast.
- Dadar's three flooding reports score 0.53 to 0.65: neighbours agree, but the flood run says
  5%.

That is the intended behaviour. A report that disagrees with the model is worth a person's
look, not an automatic rejection: it may be the model that is wrong.

## Review (reports/review.py)

The security checklist says: "Citizen labels approved by a person before any retraining."

- **Pending until checked:** a report stays pending until an operator validates or rejects it.
- **Two factors:** this needs a password and an authenticator code, as approving a red alert
  does (Stage 13).
- **Rejecting needs a reason.**
- **Only validated reports become labels:** `--labels` writes them in the columns of the
  flood label table, for Stage 20.
- **Rejected reports** drop out of the public list and of the "nearby" signal.

```bash
python -m reports.review --pending                 # highest score first
python -m reports.review --show ID                 # signals, reasons, photo path
python -m reports.review --validate ID --operator NAME
python -m reports.review --reject ID --operator NAME --note "photo is from 2019"
python -m reports.review --labels                  # data/reports/validated_labels.csv
python -m reports.review --rescore
python -m reports.review --purge-photos            # older than 90 days
```

## Limits

- **Device limits are easy to get around.** Clearing the browser, or a script, makes a new
  token. A phone number checked by one-time password would hold better, but needs a real SMS
  provider (Stage 18).
- **No check that the photo shows the place.** The location is removed from the photo before
  anything could compare it with the report's place.
  - A reviewer sees the photo but not where it was taken.
  - Checking it would mean reading the location before removing it, and keeping only the
    distance between the two.
- **The public list shows rounded places,** which in a dense area can still point to a street.
- **The score is not fitted yet.** See above.
- **The map shows TEST reports** from the demo with the rest; their `is_test` flag is in the
  list.
- **Reviewing is on the command line for now.** The operator dashboard is Stage 22.

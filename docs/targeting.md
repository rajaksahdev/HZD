# Privacy-preserving targeting (Stage 38)

An alert for one Mumbai ward should ring only the phones that are in that ward, but HazardLens
should never learn where any phone is. The phone therefore decides:
- **The server sends to everyone in the region.** Each alert goes to the region's Firebase
  topic, and every phone of the region receives it. The server never learns which phones are
  subscribed, and Firebase learns only the region.
- **The phone works out where it is.** It turns its own position into a res-8 H3 cell, on the
  phone. That position and that cell are never sent anywhere.
- **The phone looks up its wards.** The signed route pack (Stage 35) now carries a map of which
  cells lie in which ward, and the phone finds its wards there.
- **The phone acts only on alerts for its own wards.** Every other alert counts as
  "elsewhere": the phone checks and remembers it, but does not show it.

**Status: built and tested, BLOCKED** on the same Firebase project (NEEDS_FROM_ME item 6) and
phones (item 7) as Stage 37. Without Firebase, the region broadcast is logged as skipped. The
app's "Check now" pull covers the gap: it fetches the whole region's alerts and filters them in
the same way.

## The path

```
engine (signed, operator-approved)
  → delivery/send.py: for each alert message, once (logged like the CAP feed, channel fcm_topic)
      regions_for(ward)  → the region packs whose area layer has that ward (K-W → mumbai)
      topic_for(region, is_test) → hz-mumbai-test  (live alerts would go to hz-mumbai)
  → FcmPush.send_topic: Firebase HTTP v1 {topic, data, android: HIGH, ttl, collapse key}
      data.alert = the signed message exactly as stored
      data.text_en / text_hi / text_mr = wording for display (bodies dropped if over 4 KB)
  → every subscribed phone of the region: AlarmCenter.handle
      AlertInbox.receive(body, now, myAreas)
        AlertPhone.check (alert key, signature, expiry, newer sequence)   ← unchanged
        AlarmRule.action(body, areas, held)
          areas = wards of my cell in the checked pack, or null if unknown
          ward not mine and alert not already shown → "elsewhere" (not shown)
          otherwise red rings, orange notifies, cancel clears              ← Stage 37
```

## Decisions (2026-12-08)

- **Region broadcast plus a filter on the phone.** This was chosen over ward topics, which would
  tell Firebase each phone's ward. It was also chosen over sending the cell to the server, which
  is what this stage exists to avoid.
- **Unknown place counts as here.** With no cell, no checked pack, or a pack without a map, the
  phone acts on every alert of its region. It would rather warn too much than miss one.
- **An alert the phone already shows follows it.** Its updates and cancel count even after the
  phone has moved out of the ward. So a phone that moved still sees an alarm end, and stops
  ringing.
- **A border cell is in every ward it overlaps** (`cell_admin` share > 0). A phone on a border
  gets the alerts of both wards.
- **TEST and live stay apart.** They go to different topics, and the app subscribes only to
  `hz-<region>-test`. Every alert is still TEST.

## The pieces

| Where | What |
|---|---|
| `models/route_pack.py` | `body_for(..., areas, area_layer)` adds `area_layer` and `areas` (`{ward: [res-8 cells]}`) to the signed body; `areas_of(pack, cell)`; `build` reads `cell_admin` for the pack's area layer. The pack format stays version 1, because the check covers the whole body and accepts extra keys. Old packs still pass; a changed map fails the signature |
| `relay/alarm.py` | `action(body, areas=None, held=False)` returns ring, notify, clear or **elsewhere** |
| `delivery/channels.py` | `TOPIC`, `topic_for`, `topic_data`, `FcmPush.send_topic` (shares the Firebase post with `send`) |
| `delivery/send.py` | `regions_for`, `region_texts`; the `fcm_topic` row per message, with up to 3 attempts. It is skipped when no region pack has the ward or the alert has expired |
| `android/core` | `Cells` (h3-java 4.5.1, the same C library as Python h3); `RoutePack.areasOf`; `AlarmRule.action(body, areas, held)`; `AlertInbox.receive(body, now, areas)` |
| `android/app` | "Use my location" (the cell is computed on the phone, while the app is open); "Subscribe" (topic); "Check now" pulls `GET /v1/alerts` for the whole region; `AlarmCenter.myAreas` reads the wards from the held, checked pack. h3's ARM libraries are copied into the APK's `jniLibs` |

The Stage 37 ward registration (`POST /v1/devices/register`, channel `fcm`) still works and
still delivers. The app no longer offers it, because it tells the server a ward.

## Tests

- `tests/test_targeting.py` (11):
  - the rule;
  - the area runs and H3 cells in the vectors;
  - the signed map, including tampering and old packs;
  - the built Mumbai pack: every route cell is in a ward;
  - topics, the 4 KB limit, the fake Firebase post, the skip without Firebase, the region
    lookup;
  - the app sends no place (source checks).
- `tests/test_delivery.py` and `tests/test_alarm_pipeline.py` now also expect the `fcm_topic`
  row.
- Kotlin `AreasTest` (3):
  - 60 points in 6 regions give the same cell as Python h3;
  - the pack map gives the same wards as Python;
  - six phone runs (in K-W, on the K-W/L border, in L, unknown place, moved K-W→L, moved
    L→K-W) give Python's actions message by message.

## Checklist on phones (BLOCKED: items 6 and 7)

This adds to the Stage 37 checklist in `docs/alarm.md`.
1. Rebuild packs (`python -m models.route_pack --all`) and download Mumbai on both phones.
2. **Phone A:** press "Use my location" inside K-W, or type `88608b0901fffff` (K-W only).
   **Phone B:** type `88608b0b69fffff` (L only). Both press "Subscribe".
3. **Orange K-W drill**, then `python -m delivery.send`: A notifies; B logs "elsewhere" and
   shows nothing. The `deliveries` table has one `fcm_topic` row and no device row.
4. Set A's cell to `88608b0b69fffff` (L), then update to red: A still rings (held). Cancel: A clears.
5. Clear A's cell: a new K-W alert and an L alert both show (place unknown).
6. Note the results in `docs/stages/stage-38.md`.

## Limits

- **Mumbai only.** The hill packs' area layer is districts, and their alerts are TEST replays
  that are not delivered, so their topics stay unused.
- **Position only while the app is open.** There is no background location (none is asked for).
  After a move the phone uses its last cell until it is opened again. An alert it already shows
  still follows it.
- **The cell is coarse:** a res-8 cell is about 0.7 km² and can overlap two or three wards. A
  phone near a border is warned for each of them.
- **Firebase still knows the region** of a subscribed phone, and its token, like any push
  service. HazardLens itself keeps nothing per phone on this path.
- **x86 emulators:** h3-java ships no x86 Android build. There, "Use my location" fails and a
  typed cell is the fallback.

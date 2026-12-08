# Alarm pipeline (Stage 37)

A HazardLens alert now reaches the phone app.
- **A red alert rings a full-screen alarm** over the lock screen, on the alarm stream. It sounds
  even on silent where the owner allowed it.
- **Orange and lower** are a high-priority notification.
- **A cancel** clears the notification and stops the alarm.

Every alert is TEST unless an operator ran it live (`ALERTS_LIVE`), and the alarm screen always
carries the TEST banner.

Stage 38 adds a region broadcast that each phone filters by its own cell: see
`docs/targeting.md`.

**Status: built and tested, BLOCKED** on a Firebase project (NEEDS_FROM_ME item 6) and the two
phones (item 7). Without them, delivery to the app is skipped with that reason, and the app gets
alerts by **pulling** them from the API, through the same check.

## The path

```
engine (signed, operator-approved; Stage 13)
  → delivery/send.py: subscribers of the ward on channel fcm (Stage 18 rules: TEST only to
    those who take TEST, 10 an hour, cancels never held, 3 attempts, sealed contacts)
  → delivery/channels.py FcmPush: Firebase HTTP v1, high priority, collapse key = alert id
      data.alert = the signed message exactly as stored     data.text = wording, display only
  → phone: HazardMessagingService → AlarmCenter.handle
      AlertInbox.receive = AlertPhone.check (alert key hzd- only, signature, expiry, newer
      sequence; remembered across restarts) → AlarmRule (red rings, else notify, cancel clears)
  → AlarmActivity: TEST banner, wording, signed level/place/expiry, nearest safe place from the
    held route pack (Stage 35) for the saved cell, Acknowledge (rings at most 5 minutes)
```

The pull path ("Check now") reads `GET /v1/alerts?ward_id=` and `/v1/alerts/{id}/text`. Those
bodies are byte-identical to the stored ones and verify. It hands each to the same
`AlarmCenter.handle`. There is no other way in: nothing unsigned rings or notifies, and a debug
build trusts no test key.

## Decisions (2026-12-08)

- **Only red rings** (`relay/alarm.py`, mirrored by `AlarmRule` in `android/core`). An update
  that lowers red to orange stops the ringing.
- **What decides:** the signed fields only, never the display text.
- **Key separation:** the app ships two public trust stores, `alert_keys.json` (`hzd-`) and
  `pack_keys.json` (`hzp-`). An alert signed with the pack key is refused as "unknown key", and
  so is a pack signed with the alert key (decision 2).

## Server

| Piece | What |
|---|---|
| `POST /v1/devices/register` | `{token, wards, lang, consent, test}`. The Firebase token is sealed like every contact (Stage 18). Refused without consent, for an unknown ward or for a malformed token |
| `POST /v1/devices/unregister` | `{token}` |
| `delivery/channels.py FcmPush` | Talks to `fcm.googleapis.com` only. Login uses the service-account key at `FCM_SERVICE_ACCOUNT_PATH` (default `secrets/fcm.json`, gitignored) through google-auth. A 404 or UNREGISTERED ends the subscription; 429 and 5xx are retried; without the key, the delivery is skipped with "Firebase not set up (NEEDS_FROM_ME item 6)" |
| `relay/alarm.py` | The rule |

Size: a signed alert is at most about 530 bytes. With the Marathi wording, a message stays under
Firebase's 4 KB; if it would not, the wording's body is dropped and the title kept.

## App

- **Firebase in the build:** the `firebase-messaging` library (BOM 35.2.0) is always in the
  build. The `google-services` plugin is applied only when `android/app/google-services.json`
  exists (gitignored; CI gets it as a secret later). Without it, the app builds and runs, and
  "Register" says Firebase is not set up.
- **Permissions:**
  - notifications (asked on Android 13+);
  - full-screen alarm (Settings on Android 14+);
  - Do Not Disturb access (Settings; this is what lets red ring on silent);
  - vibration.

  The main screen shows which of these are granted.
- **Main screen, "Alerts (TEST)":**
  - permission buttons;
  - ward;
  - Register (Firebase token → API);
  - Check now (pull);
  - the alerts held.

  The region and cell typed above are saved for the alarm screen's nearest safe place.

## Tests

- **`tests/test_alarm_pipeline.py`** (10):
  - the rule;
  - the vector actions;
  - the trust stores;
  - the Firebase message on a fake Firebase, which the Python phone accepts and rings;
  - Firebase errors;
  - the skip without a key;
  - registration, which is sealed and refuses bad input;
  - a red TEST alert from the database to a registered phone, byte for byte;
  - the app source: one way in, red only, `hzd-` only.
- **Kotlin `android/core`:** 14 tests.
  - `VectorsTest` checks every action against Python's.
  - `AlertInboxTest` covers ring, notify and clear, remembering across a restart, and refusing
    pack-key and forged alerts.

## Two-phone checklist (BLOCKED: items 6 and 7)

Run this when the Firebase files and the phones are here. Phone A has Android 13 or later;
phone B is the 2 GB one if available.
1. Put `google-services.json` in `android/app/`, put the key in `secrets/fcm.json`, then build
   and install with `./gradlew :app:installDebug`.
2. On both phones: allow notifications, the full-screen alarm and Do Not Disturb access, and
   check that the status line says "yes" three times.
3. Set the API to the PC's LAN address. Download the Mumbai pack; set cell `88608b0b69fffff`.
   Register phone A for K-W and phone B for L.
4. **Orange:** issue a TEST orange drill for K-W from the console (drill operator), then run
   `python -m delivery.send`. A gets a notification within 10 s; B gets nothing.
5. **Red, locked:** with A locked and on silent, update the drill to red. A rings full screen
   over the lock screen, shows TEST, the wording and the nearest safe place; Acknowledge stops
   it.
6. **Downgrade:** update to orange. Ringing stops and the notification is replaced.
7. **Cancel:** the notification clears and "Alert ended" shows.
8. **Replay:** resend the old red message (`python -m delivery.send --alert ID` after resetting
   its log row). A refuses it as "old" in the log, even after the app is restarted.
9. **Offline:** turn on flight mode, issue red, turn flight mode off within the alert's TTL.
   The alarm arrives late but rings. Past the TTL, it never rings.
10. **Doze:** leave A idle for 1 h on battery, then issue red. It should ring within 30 s
    (high-priority messages wake the app).
11. Note the times and results in `docs/stages/stage-37.md` under "Checked on phones".

## Limits

- **Not run on a phone or an emulator yet:** this is blocked on items 6 and 7.
- **Ward-level targeting:** registration is by Mumbai ward. Stage 38 adds the region broadcast
  with a filter on the phone, which tells the server nothing about where the phone is
  (`docs/targeting.md`). The app now offers that path instead of registering.
- **Wording:** the wording sent is the language the phone registered with (en, hi or mr). The
  alarm screen's own labels are English.
- **No app icon yet** (lint warning); debug builds only.

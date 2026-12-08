# Stage 37: Alarm pipeline

Date: 2026-12-08 · Status: built and committed 2026-12-08; **BLOCKED** on a Firebase project
(NEEDS_FROM_ME item 6) and two phones (item 7)

## Plan accepted on 2026-12-08

- **Server:** it sends each signed alert as a Firebase data message on the new delivery channel
  `fcm`. Phones register a token for their ward.
- **Phone:** it checks the message with the Stage 36 check, then rings, notifies or clears.
  - **Only red rings** the full-screen alarm (the user's choice); orange notifies; a cancel
    clears.
  - **The alarm screen** has a TEST banner, Acknowledge, and the nearest held route.
- **Without Firebase:** a path that runs without Firebase. It became a **pull from the API**,
  not a debug test key, so no build trusts anything but the real public alert key.
- **Tests:** a fake Firebase on the server side. The two-phone checklist is written but
  BLOCKED.

## What was found while building

- **The signed body travels whole.** A signed alert is about 530 bytes, so the push carries the
  signed message exactly as the engine stored it, and the phone checks the signature itself.
  The served copies from `/v1/alerts` are byte-identical to the stored ones and verify.
- **Sound.** A full-screen intent is only shown when the phone is locked or idle. The alarm
  notification is therefore also `FLAG_INSISTENT` on an alarm-stream channel, so it keeps
  sounding until it is seen.
- **Firebase without its file.** The Firebase library can be in the build without its config
  file. Only the `google-services` plugin needs the file, so it is applied conditionally.

## What changed

- **Server:**
  - `relay/alarm.py` (the rule);
  - `delivery/channels.py` (`FcmPush`, `fcm_data`);
  - the `fcm` channel in `delivery/subscribers.py` and `delivery/send.py`, where the raw signed
    body goes to Firebase;
  - `POST /v1/devices/register` and `/unregister` in `api/main.py`;
  - `.env.example` `FCM_SERVICE_ACCOUNT_PATH`.
- **Vectors:** `scripts/android_vectors.py` adds an alarm run (orange, red, downgrade, cancel,
  after) with Python's action. `--app-keys` also writes `alert_keys.json` (`hzd-` only).
- **Core:** `Alarm.kt` (`AlarmRule`, `AlertInbox` with saved state); `AlertPhone` takes and
  exposes its state; tests `AlertInboxTest` (3) and `VectorsTest` (actions).
- **App:**
  - `AlarmCenter`, `AlarmActivity` with `AlarmSound`, `HazardMessagingService`,
    `AlertsSection`;
  - manifest permissions;
  - Firebase BOM 35.2.0 and the conditional google-services plugin 4.6.0;
  - version 0.37.0.
- **Tests:** `tests/test_alarm_pipeline.py` (10).
- **Docs:** `docs/alarm.md` (with the two-phone checklist), `docs/android.md`,
  `docs/delivery.md`, README, CLAUDE.md, ROADMAP row 37.

## Checked

- **Python:** a red TEST alert goes from the database through `delivery/send.py` to a fake
  Firebase. The data that arrives is the stored body byte for byte, and the Python phone
  accepts it and rings.
- **Kotlin:** the core takes the same decisions as Python on every vector. The debug APK builds
  (17.4 MB), and Android lint reports no errors.

## Checked on phones

Not yet: this is BLOCKED on items 6 and 7. Follow the checklist in `docs/alarm.md`.

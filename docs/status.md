# After an alert: check-ins, safe / need help, SMS fallback (Stage 40)

Everything here is TEST. A text or answer is live only when its alert is live and
`ALERTS_LIVE=1`; the outbox refuses a live text otherwise.

## Check-ins (opt-in)

- **Off by default.** On the app's main screen, "Check-ins after an alert": the owner ticks the
  consent box for the ward(s) of the saved cell and may add a backup mobile number.
- **What the server gets:** the wards (not the place), the language, and a random device id and
  secret. Only the SHA-256 of the secret is stored. A backup number is sealed like every other
  contact (`delivery/seal.py`) and shown masked (`+91 x 0040`).
- **Receipts:** every alert the phone shows (through `AlarmCenter.handle`, by push or pull) is
  confirmed: `POST /v1/checkin/receipt`. A receipt for a later message covers the earlier ones.
- **Answers:** "I am safe" / "I need help" on the alarm screen and under each alert in the list:
  `POST /v1/checkin/status`. Only "need help" carries the phone's res-8 cell. Answers are taken
  for 6 hours after the alert, at most 20 an hour per phone, and only for the phone's own wards;
  a TEST phone answers TEST alerts only.
- **Stop:** "Stop check-ins" ends the device and its backup number on the server.

API: `POST /v1/checkin/register | receipt | status | unregister` (`status/checkins.py`).

## SMS fallback

`delivery/fallback.py`, run by `python -m delivery.send` after the ordinary delivery pass.

- A phone with a backup number and **no receipt** gets the alert by SMS after **3 minutes for
  red** and **10 minutes for orange** (at most 3 tries, then it is logged as failed).
- Updates and cancels follow by SMS only to people who already got that alert by SMS.
- A backup-number subscriber is never texted by the ordinary pass (`fallback_for` is set); only
  the fallback pass decides.

## The SMS gateway (phone B)

```
delivery/send ──► sms_outbox ──► sms_bridge (PC, 127.0.0.1:8030) ◄── adb reverse ──► gateway app ──► SIM
                                     ▲                                                      │
   status/sms.receive ◄── /gateway/inbound ◄──────────────── SMS received ◄─────────────────┘
```

- `SMS_CHANNEL=gateway` in `.env` puts real texts in the outbox; empty keeps the simulation.
- **Daily cap:** `SMS_DAILY_CAP` (80) on the server, and the phone stops at 95 a day itself.
  Ordinary Indian SIMs allow about 100 texts a day.
- **Signing:** every bridge request is signed with a shared 32-byte key (HMAC-SHA256 over
  method, path, time and the body's hash; 5 minutes' leeway), checked the same way in Python
  (`delivery/gateway.py`) and Kotlin (`android/core` `Gateway`) on shared vectors.
- The bridge opens sealed numbers with the contact key; the public API never does. It listens on
  127.0.0.1 only, so the phone reaches it over USB, not the network.

Setup, once:

```bash
python -m delivery.gateway --new-key                   # secrets/sms_gateway.key (never printed)
cd android && ./gradlew :gateway:assembleDebug && adb -s R9ZNC04GP3J install -r gateway/build/outputs/apk/debug/gateway-debug.apk
adb -s R9ZNC04GP3J reverse tcp:8030 tcp:8030
python -m delivery.gateway --pair R9ZNC04GP3J          # key over stdin into the app's files, opens the app
python -m delivery.sms_bridge                          # keep running beside the API
```

On the phone: allow SMS and notifications, tap "Check bridge" (it should say `bridge ok`), then
"Start gateway".

## Replies by SMS

A text to phone B goes to `POST /gateway/inbound` and `status/sms.receive`:

- **Reading it** (`status/replies.py`): English, Hindi and Marathi, Devanagari or Latin, one typo
  allowed. Help words win; "not safe" is help. Anything else is "not understood".
- **Linking:** a number that subscribed (or gave a backup number) is linked to the latest alert
  for its wards; the confirmation text (in the subscriber's language, "TEST ..." and 112 for
  help) is queued. A number that never subscribed is stored sealed, **never** answered.
- **Duplicates** (same number, time and text) are stored once.

## On the console

- **Active alerts** gain a "Check-ins" column: phones that confirmed, safe, need help, no answer,
  SMS fallbacks.
- **Calls for help** (last 24 hours): ward, source, masked number, cell, alert. "Reveal number"
  always asks for a fresh authenticator code, and every reveal (allowed or refused) is in the
  action log.

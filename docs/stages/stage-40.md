# Stage 40: After-alert status, SMS fallback, drills

Date: 2026-12-09 · Status: built; **phone drill next** (phones and SIM received 2026-12-09)

## Plan accepted on 2026-12-09

The user said to build first and do the phone checks later, and took these recommendations:

1. **SMS number:** our own small gateway app on phone B (Samsung, Airtel SIM), not a paid
   provider. A provider can be added behind the same outbox later.
2. **Numbers in the console:** masked; the full number only after a fresh second factor, and
   every reveal is logged.
3. **Fallback timing:** SMS after 3 minutes for red and 10 for orange without a receipt.
4. **Order:** build and test everything first, then the phone checks of 37–40 together.

## What was found while building

- **A drill would have become the ward's alert.** Forecast runs look up the ward's active alert;
  a drill alert would have been updated or cancelled by the rules. `active_alerts` now skips
  `drill-` runs.
- **The drill operator could have acted on anything.** `drill_guard` limits it to TEST messages
  of `drill-` runs (approve, reject, cancel), and the console refuses its login.
- **TOTP codes are single-use.** A drill that starts, updates and cancels within 30 s would reuse
  a code; the drill operator uses the next step's code when this one is spent (within the
  allowed drift) and otherwise waits.
- **The pairing key must not go on a command line:** `am start --es key ...` is logged on the
  phone. The key goes over stdin into the app's private files (`adb exec-in run-as`).
- **Reply words:** "no" is not a negation ("no problem" is safe) and help always wins over safe.
- **The narrow Samsung screen** wrapped "Check now" into a squeezed button: the button rows are
  now flow rows.

## What changed

- **Server:** migration `009_after_alert.sql` (app devices, receipts, answers, SMS outbox and
  inbox, `subscribers.fallback_for`); `status/` (checkins, replies, sms); `delivery/outbox.py`,
  `fallback.py`, `gateway.py`, `sms_bridge.py`; `GatewaySMS` and `sms_channel()` in
  `delivery/channels.py`; `delivery/send.py` runs the fallback pass; `POST /v1/checkin/*` in
  `api/main.py`.
- **Drills:** `drills/` (operator, run, report, CLI); `alerts/engine.py` (`drill_guard`,
  `DrillOnly`, active alerts without drills); `console/auth.py` refuses the drill operator.
- **Console:** check-ins column, calls for help, "Reveal number" with a fresh code
  (`POST /api/reveal`, logged).
- **Android:** core `Gateway` (+ 2 tests on new `gateway` vectors); app `CheckIn.kt`, receipts
  from `AlarmCenter`, safe / need help on the alarm and alert list, check-in box, flow rows,
  version 0.40.0; new module `android/gateway` (foreground service, SMS send and receive,
  signed bridge calls). CI builds the gateway too.
- **Settings:** `SMS_CHANNEL`, `SMS_DAILY_CAP` in `.env.example`.
- **Tests:** `tests/test_after_alert.py` (39).
- **Docs:** `docs/status.md`, `docs/drills.md`, `docs/android.md`, README, CLAUDE.md, ROADMAP
  row 40, NEEDS_FROM_ME row 8.

## Checked

- **Python:** 769 passed and 2 skipped (Nepal, by design), so 771 (39 new). Ruff check is
  clean; `ruff format --check` flags only `tests/test_evaluation.py`, as before this stage.
- **Kotlin:** 25 core tests pass (2 new: signatures match Python on the shared vectors).
- **Builds:** app debug APK 17.8 MB (0.40.0), gateway debug APK 5.5 MB (no H3 library in it).
  Android lint: no errors in either (the gateway declares the telephony feature it needs).
- **Not checked:** the console page in a browser (the API under it is tested), and anything on
  a phone.

## Checked on phones

Not yet. Set up the gateway (`docs/status.md`) and run the phone drill in `docs/drills.md`,
together with the checklists of Stages 37–39.

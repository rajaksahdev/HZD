# Drills (Stage 40)

A drill is a real TEST alert for one ward, sent through the whole chain (approval, signing,
CAP feed, Firebase, the phones, the SMS fallback), then watched and written up.

```bash
python -m drills run --ward K-W --level red --watch 15     # start, deliver, watch 15 min, report
python -m drills start --ward K-W --level orange --minutes 60
python -m drills update ALERT_ID --level red
python -m drills cancel ALERT_ID --reason "drill ended"
python -m drills watch ALERT_ID --minutes 10
python -m drills report ALERT_ID                          # docs/drills/drill-ALERT_ID.md
```

## Rules

- **Approval is never skipped** (accepted decision 1, 2026-12-01). The drill operator
  `drill-operator` approves through the real `approve_as`, with its password and a TOTP code
  from its own secret in `secrets/drill_operator.json` (made on first use; a lost or stale file
  re-keys the account, so old factors die).
- **The drill operator acts on drills only:** `alerts/engine.drill_guard` refuses it for any
  message that is not TEST or whose run id does not start with `drill-` (approve, reject,
  cancel). It cannot sign in to the console.
- **Forecast runs leave drills alone:** `active_alerts` skips `drill-` runs, so a drill never
  becomes a ward's current alert for the rules.
- Every step is in the operator action log.

## The report

`docs/drills/drill-<alert id>.md`: the signed messages (sequence, type, level, approved by,
time), deliveries by channel and status, phones that confirmed and how fast, answers (safe /
need help, by app or SMS), SMS fallbacks and how many were sent, and the timeline.

## Phone drill (with the two phones)

1. Phone A (vivo): app set up, cell saved, Subscribe, then Check in with **phone A's own
   number** (the Jio SIM) as the backup number.
2. Phone B (Samsung): gateway running (`docs/status.md`), bridge running on the PC,
   `SMS_CHANNEL=gateway` in `.env`.
3. `python -m drills run --ward K-W --level red --watch 15`.
4. On A: the alarm rings; tap "I need help". The console's "Calls for help" shows it.
5. Turn off Wi-Fi and mobile data on A (not flight mode: SMS must still arrive), don't tap
   "Check now", and run a second drill. After 3 minutes B texts A.
6. Reply "SAFE" (or "सुरक्षित") to that text from A: a TEST confirmation comes back from B.
7. Read the report in `docs/drills/`.

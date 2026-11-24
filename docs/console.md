# Operator console (Stage 22)

Plan: "Operator view: active alerts, approvals, delivery reach, false alarms." Done when:
"Operator can approve, cancel and see reach."

**Status: met.** The demo drill (step `console`) acts as on the morning of 19 Aug 2025:
- A TEST operator logs in with a password and an authenticator code.
- They approve the red flood draft for K-W (Andheri West). It goes to the CAP feed and one
  simulated SMS subscriber: reach 1 of 1, plus the feed.
- They cancel it as a false alarm. The cancel is signed and delivered too, and the console
  records the outcome as "false alarm (operator)".
- Login to cancel, delivery included, takes about 0.2 s.

A test (`tests/test_console.py`) does the same through the HTTP interface. It also covers:
refused logins, a second code when the login is old, a reused code, a rejected draft, the
action log, logout and idle timeout.

```bash
python -m alerts.operators --add NAME             # once: password, then an authenticator secret
python -m console                                 # http://127.0.0.1:8020
python -m console --at 2025-08-19T07:00+05:30     # a drill: act as at that time
```

## Where it runs

The console runs **beside the alert engine, on the machine that holds the signing key**. It
listens on 127.0.0.1 only. The public API (`api/main.py`) still only reads alerts and never
opens the key. The security checklist asks for exactly this split: "Signing key stored off the
public API machine".

After an approve or cancel, the console runs the delivery service (Stage 18) for that alert,
so reach shows at once. That means this machine also holds the contact and VAPID keys in
`secrets/`. If delivery fails, the send still stands; the next delivery run retries.

In the pilot, the API, the engine and the console all run on one laptop. The split is in the
code and the network binding, not yet in hardware.

## Logging in and sending

| Step | Needs |
| --- | --- |
| Log in | name, password (scrypt) and a six-digit authenticator code (TOTP); five failures lock the account for 15 minutes |
| Look | a session: an HttpOnly, SameSite=Strict cookie; the database keeps only its SHA-256 |
| Approve or cancel (both send a signed message) | both factors in the last **5 minutes**: the login counts; after that, a fresh code |
| Reject a draft (sends nothing) | the session and a reason |

- **Batches:** one fresh code covers a batch: tick several drafts and approve them together.
- **Codes:** a code works once, so a fresh code must be newer than the last one used.
- **Session limits:** a session ends after 15 minutes idle, 8 hours after login, or on
  logout.
- **Action log:** every login, refused code, approval, rejection and cancel goes in
  `operator_actions`, refused ones too, with the real time and, in a drill, the time acted as.

**Browser guards:**
- Every POST needs the header `x-hazardlens-console: 1`, which a form on another site cannot
  send.
- Requests whose host name is not 127.0.0.1 or localhost are refused, so a page on another
  host name cannot reach the console (DNS rebinding).
- The page allows no inline script and no outside content (CSP `default-src 'self'`). Data is
  put on the page as text, never as HTML.

## What it shows

**Waiting for approval.** These are drafts the engine held (Stage 13 rules). For each:
- why it waits: red, lowers or ends a red alert, low trust, or ward over its false-alarm
  target;
- the change for an update (orange → red);
- the risk window and the ward's population.

Red comes first. Drafts can be approved or rejected one at a time or in a batch.

**Active alerts.** These are alerts in force, with:
- the message number and who approved it ("sent by the rules" for orange);
- expiry;
- **reach**.

Each has a Cancel button that asks for a reason. Clicking a row shows every signed message and
the delivery log.

**Reach.** This counts subscribers, not people: nobody knows how many people read a
message.
- **Could get it:** active subscribers following the ward who accept this kind of alert. TEST
  alerts go only to subscribers who accept TEST. The delivery service picks them the same way.
- **Got it:** how many each channel reached: SMS, web push, and Telegram once it exists.
- **Also shown:** failed and skipped deliveries, whether the CAP feed has it, and the ward's
  population for scale.

**False alarms.**
- **Per ward:** the measured share of flood alert-days that no report confirmed, against the
  ward's target (Stage 13). A day without a report counts as unconfirmed, so this is an upper
  bound. All 24 wards are over the 50% target, which is why every new flood alert waits here.
- **Last 14 days:** every alert sent, with its outcome:

| Outcome | Meaning |
| --- | --- |
| confirmed | a validated citizen report in the ward saw flooding during the alert |
| false alarm (operator) | an operator cancelled it, and no validated report saw flooding |
| not seen | only validated "no flooding" reports |
| no reports | no validated report either way: the usual case today |
| no outcome data | heat: there are no heat outcome reports |

TEST alerts count only TEST reports, and real alerts only real ones.

**Action log.** This shows the last 30 actions.

## Drills

`--at` sets the time the console acts as at, and that clock runs on from there. Drafts, active
alerts and reach are those of that moment, and anything approved or cancelled is issued at that
time, as with the engine's `--at`. Logins, codes and sessions always use the real clock. A
draft created after the drill time cannot be approved in it.

## Limits

- **One machine in the pilot.** The console, the engine and the API share a laptop, and the
  key files are unencrypted on disk.
- **No roles.** Every operator may approve, reject and cancel, and nobody approves another
  operator's work.
- **Reach is per subscriber.** Read receipts do not exist for SMS, and web push only says
  the push service took the message.
- **Outcomes need validated reports.** There are almost none yet (Stage 19), so most alerts
  end as "no reports".
- **Not covered:** validating citizen reports (`python -m reports.review`) and promoting a
  model (`python -m feedback.cycle --promote`) still use the command line with both factors.
- **The demo drill leaves rows behind.** It removes its earlier messages and operator before
  each run, but when it has to make the 19 Aug drafts again, the engine marks the 23 other
  wards' waiting drafts as superseded. Those rows stay in `alert_messages`.

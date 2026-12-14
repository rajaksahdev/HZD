# HazardLens: Semester 3 and final report

Ward-level flood, heat and landslide warnings for Mumbai's 24 wards: from forecast to signed
alert, in English, Hindi and Marathi, to the phone and back through citizen reports to the
model. Stages 16 to 23 of the project plan, and the project as a whole. Written 24 November
2026.

HazardLens is a decision-support prototype. Official warnings come from IMD, NDMA and the
Maharashtra state authorities. Every run and alert the prototype has made is marked TEST.

> **Second plan (Stages 24–43):** cells and five hill regions, flood v2, the landslide and
> lake-burst work, the phone app, check-ins and SMS fallback are reported in
> `docs/report_plan2.md` (9 December 2026), with the end-to-end run in `docs/e2e2.md`.

## Summary

- **The whole chain runs in one command.** `python -m scripts.e2e` replays 19 August 2025, a
  real Mumbai flood day, as a TEST hindcast, and goes from forecast to model update:
  1. a day-ahead forecast, made only from forecasts that existed the night before;
  2. alert rules, then an operator approving one red alert on the console;
  3. delivery as an SMS in Marathi, a web push in Hindi and the CAP feed;
  4. three citizen reports of flooding, validated by the operator;
  5. a retraining cycle, and a new model version.

  The computing from forecast to phone takes 1.3 s on a laptop. The whole run takes
  190.9 s, almost all of it retraining. Details: `docs/e2e.md`.
- **People get alerts in their own language.** Alerts render from fixed templates in English,
  Hindi and Marathi, with spoken versions (MMS-TTS) and picture cards. The Hindi and Marathi
  have not been reviewed by a native speaker yet. Until they are, only TEST alerts go out in
  them.
- **Alerts are signed and need a person where it matters.**
  - Every message is signed (Ed25519), numbered and has an expiry.
  - Red alerts, and every flood alert while the model over-warns, go out only after an
    operator approves them on the console, with a password and an authenticator code.
  - The console shows each alert's reach and the false alarms per ward.
- **The assistant never makes up an answer.** Risk, shelter and alert answers are fixed
  sentences filled from the API. Advice is quoted word for word from IMD and NDMA guidance,
  with its source. It answered 57 of 60 frozen test questions (Stage 17).
- **Citizen reports close the loop, behind a person.**
  - Each report is checked, its photo stripped of metadata, and scored. It becomes a label
    only after an operator validates it.
  - A fixed rule, written before any candidate exists, decides whether a retrained model
    replaces the one in use.
  - In the end-to-end run the rule kept the current model. The reports agreed with floods
    the labels already held, so they taught the model nothing new. That is the right call.
- **Offline relay holds up under attack, in simulation.** Phones passing alerts on without a
  network accepted none of 405 forged, altered, old or repeated packets. Coverage is all or
  nothing: enough app users close together reach almost everyone, too few reach almost
  nobody.
- **The weak point is still the flood model's ground truth.** Its labels have no heavy-rain
  days without flooding, so it flags 43% to 60% of monsoon ward-days. Every ward is over its
  false-alarm target, so every flood alert waits for a person. The fix is BMC waterlogging
  records and "no flooding here" reports from a real monsoon. Neither can be made up.

## Stages against the plan

### Semester 3

| Stage | Done when (plan) | Status | Evidence |
|---|---|---|---|
| 16. Templates and voice | One alert renders in three languages with audio | Met; Hindi and Marathi not reviewed by a native speaker | `docs/templates.md`, `docs/review/` |
| 17. Assistant | 20 test questions answered correctly per language | Close: 19, 20 and 18 of 20 (en, hi, mr) | `docs/assistant.md` |
| 18. Delivery | One alert reaches three channels and is logged | Met with CAP feed, web push and simulated SMS; Telegram waits for a bot token | `docs/delivery.md` |
| 19. Citizen reports | Reports stored and scored | Met | `docs/reports.md` |
| 20. Feedback loop | One retraining cycle documented | Met; no real validated reports yet | `docs/feedback.md`, `docs/feedback/` |
| 21. Offline relay simulation | Coverage graphs; zero fake packets accepted | Met (simulation, not radio) | `docs/relay.md`, `docs/relay/` |
| 22. Command dashboard | Operator can approve, cancel and see reach | Met | `docs/console.md` |
| 23. Final integration | Forecast to local-language alert to citizen report to model update, in one run | Met; the model update is a sandbox drill (see below) | `docs/e2e.md`, this report, `docs/poster/` |

### The whole project

| Semester | Stages | Delivered | Report |
|---|---|---|---|
| 1 | 0-8 | Data pipeline and QC, labels and ward features, forecast correction, tide and flood models, risk runs in PostGIS, API and map, replay with lead time | `docs/report_sem1.md` |
| 2 | 9-15 | Heat stress, landslide susceptibility and risk, six-model blend and trust, impact and routes, signed alerts with operator approval, official SACHET alerts, model registry | `docs/report_sem2.md` |
| 3 | 16-23 | Languages and voice, assistant, delivery, citizen reports, feedback loop, offline relay, operator console, end-to-end run | this report |

There is a commit for each stage (24 commits with this one), and 292 tests (`pytest`). The demo
(`python -m scripts.demo`) builds every stage from a fresh clone and checks each one.

## What was built in Semester 3

### 16. Templates, voice and picture cards

A signed alert carries no words: a hazard, a level, a ward and an action code. Templates in
English, Hindi and Marathi turn it into:
- a headline, the validity and an instruction;
- notes (TEST, low trust) and emergency numbers;
- a spoken text, with numbers written as words so the voices can read them;
- an SVG picture card in the level's colour.

Speech uses Meta's MMS-TTS voices, offline on the CPU. CAP files carry one `<info>` block per
language. A language goes live only once a native speaker has signed off its templates; the
sign-off is stored with a SHA-256 of the text signed. Nobody has signed off yet.

### 17. Assistant

The assistant answers in the language of the question. It recognises the place, hazard, day
and intent with rules; no language model is used. Risk, shelter and alert answers come from
the API through fixed templates. Advice quotes 234 passages of official guidance (IMD, NDMA),
found with pgvector and multilingual-e5-small, with the source shown. Results:
- the first frozen test set: 57 of 60;
- a second set, written before the fixes: 29 of 30;
- the weak spot is heatstroke first aid.

### 18. Delivery

- **Channels:**
  - a CAP 1.2 feed, with an Atom index;
  - web push: encrypted (RFC 8291) and signed (VAPID); checked in real Chrome through Google's
    push service;
  - SMS through a simulated gateway, in 3 segments at most.
- **Contacts:** sealed (X25519), so the public API can store them but not read them back.
  Consent is recorded and contacts are purged after 90 days.
- **The log:** every delivery is logged once per subscriber and channel, with retries and a
  rate limit per subscriber.

### 19. Citizen reports

The map's "Report what you see" sends a report: flooding or not, the water level, a photo and
a note.
- **Checks:** inside the 24 wards, in the last 48 hours, and limits per device by keyed hash.
- **Photos:** checked by content, and re-encoded so GPS and all other metadata are gone.
- **Score:** from five signals, with the reasons kept: the flood run, neighbours, known
  flooding spots, evidence and timeliness.
- **Review:** an operator validates with two factors before a report can become a label.

### 20. Feedback loop

One cycle:
- compares validated reports with the model in use;
- checks drift: PSI of each input, and how often each monsoon would be flagged;
- retrains a candidate and scores both the same way: held-out 2024-2025 labels, and warnings
  over the 2025 monsoon;
- applies the fixed promotion rule.

Promotion needs an operator's two factors and registers a new MLflow version. The first real
cycle had no validated reports, so its decision was "no change". It showed the 2025 inputs a
little drier than earlier years (PSI 0.13 to 0.16) and the over-warning (43% to 60% of
ward-days).

### 21. Offline relay simulation

A 500 m patch with the network down. App users pass a signed alert to phones within range;
each phone relays a message once and at most 3 times per alert, and does not trust the hop
counter.
- **Sweep:** 320 settings of adoption, spacing, range (10 to 100 m) and hop limit.
- **Attack test, with real signatures:** 0 of 405 fake packets accepted, and no old or repeated
  message. The real update still reached every honest phone with half the phones dropping
  everything.

### 22. Operator console

`python -m console` runs beside the alert engine and its signing key, and listens on this
machine only. It shows:
- the drafts waiting and why;
- active alerts with their reach by channel;
- the false-alarm share per ward and the outcome of each recent alert;
- the action log.

Approving or cancelling needs both factors in the last 5 minutes, or a fresh code. A drill
mode acts as at a past time.

### 23. Final integration

The end-to-end run, its timings and the public API's response times are in `docs/e2e.md`.
The summary:

| Step | As at | Seconds |
| --- | --- | ---: |
| forecast (Stages 4-7, 11) | 18 Aug 2025 00:00 IST | 0.68 |
| alert rules (Stage 13) | 18 Aug 2025 00:00 IST | 0.07 |
| operator approves (Stage 22) | 18 Aug 2025 00:30 IST | 0.54 |
| local language (Stage 16) | 18 Aug 2025 00:30 IST | 3.80 |
| citizen reports (Stage 19) | 19 Aug 2025 19:00 IST | 0.16 |
| operator validates (Stage 19) | 19 Aug 2025 19:30 IST | 0.20 |
| feedback cycle (Stage 20, sandbox) | after the event | 184.32 |
| model update (drill) (Stages 15, 20, sandbox) | after the event | 0.43 |
| **whole run** | | **190.9** |

Public API, median of 20 calls in-process: GET /v1/wards 49.3 ms, GET /v1/risk 13.5 ms, GET /v1/alerts 9.9 ms, GET /v1/alerts/{id}/text 9.6 ms, GET /v1/alerts/{id}/cap 13.5 ms, GET /v1/ask 14.0 ms.

**The model update is a drill.** TEST labels must never train the real model. So the cycle
runs on a copy of the flood model and an empty MLflow store, `data/e2e/sandbox/`.
1. The fixed rule's verdict is recorded as it is: **keep current**.
2. The candidate is then put in use anyway, in the sandbox only, tagged "rule bypassed".
3. The forecast is run again with the new version.

This tests every link: label, retraining, versioned model, new run. It does not pretend the
model improved. It did not: the reports repeat a flood the labels already hold, so the candidate scores exactly like the model in use (Brier 0.0027 both) and F-N stays at p = 0.9724; 0 wards changed.

## Security checklist (plan section 8)

| Item | Status |
|---|---|
| Signing key stored off the public API machine; alerts carry a key ID | Key ID on every message. Only the engine and the console open the key; the public API never does. In the pilot all run on one laptop, so the split is in code and network binding, not hardware |
| Every alert has a sequence number and expiry; cancel and update messages work | Met (Stage 13; receivers drop a sequence not above the last) |
| Re-broadcasts capped per alert ID; hop counter not trusted | Met in the relay simulation (Stage 21) |
| Citizen labels approved by a person before any retraining | Met: only reports validated with two factors become labels; TEST labels only in a sandbox |
| Risk answers come from templates, never free LLM text | Met (Stage 17: no language model at all) |
| Rate limits per device or account, not per IP | Met for reports (per device hash) and delivery (per subscriber) |
| Two-factor login for operators | Met: password (scrypt) and TOTP, lockout after 5 failures |
| Uploads limited by size and type; photo location metadata removed | Met: 5 MB, JPEG, PNG and WebP by content, 40 MP, re-encoded without metadata |
| Contact details encrypted; consent recorded; 90-day retention | Met: sealed contacts, consent time, purge |
| Secrets only in .env; nothing sensitive in Git | Met: `.env`, `secrets/` and `*.pem` are ignored; keys are generated on each machine |
| Every demo alert marked TEST | Met: every run and message is TEST unless `ALERTS_LIVE=1` and the run is live |

## Limits to state (plan section 9)

- **Not available free:** IMD radar and hourly station archives, BMC station history, real
  SMS and WhatsApp sending. SMS is simulated, and Telegram waits for a bot token.
- **Few labels:** flood labels are few and built by hand from news reports, so ward-level
  accuracy is indicative. There are no heavy-rain days without flooding, so the flood model
  over-warns, and every flood alert needs an operator.
- **Coarse rain:** satellite and gridded rain pixels are about 11 to 25 km wide. Ward
  differences come from terrain, drainage, low-lying land and population, not from rain.
- **Simulation only:** relay results are from simulation, not a real valley or street.
- **No native-speaker review:** Hindi and Marathi alert text has not been reviewed by a native
  speaker.
- **News-based landslide catalogue:** it learns where landslides get reported. The GSI
  inventory was not obtained.
- **OSM shelters:** shelters are OpenStreetMap candidates, not BMC's designated list.
- **NDMA permission:** NDMA's terms ask for permission to reproduce its guidance. The request
  is drafted in `docs/assistant.md` but not yet sent, so the repository is private until it
  is granted.
- **No archive:** SACHET keeps none, so official and HazardLens alerts can be compared only
  from the first poll on.
- **Decision support only:** HazardLens is a prototype; official warnings remain with IMD,
  NDMA and the state authorities.

## What would make it real

1. **Ground truth for floods.** BMC waterlogging records, and "no flooding here" reports
   through one monsoon, for the heavy-rain days without flooding the model has never seen.
   Then retrain, and measure false alarms over ward-days that have an outcome.
2. **A native speaker** for each of Hindi and Marathi to review and sign off the templates
   (`docs/review/`).
3. **A second machine** for the alert engine, the console and the signing key, away from the
   public API.
4. **SMS and Telegram:** a DLT-registered SMS template and provider, and a Telegram bot token.
5. **A monsoon of polling** of SACHET, to compare official and HazardLens alerts ward by ward.

## Reproduce

```bash
git clone <repo> && cd hazardlens
bash start.sh                     # Python env, PostGIS + Redis, wards, map build
source .venv/Scripts/activate     # .venv/bin/activate on Linux/macOS
python -m scripts.demo --serve    # every stage and its check, then the map on :8000
python -m scripts.e2e --report docs/e2e.md     # the end-to-end run alone (about 3.5 min)
python -m console --at 2025-08-19T07:00+05:30  # the operator console, as on that morning
```

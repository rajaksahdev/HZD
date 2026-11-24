# End-to-end run (Stage 23)

Plan: "End-to-end demo, measured timings, report, poster or paper." Done when: "Forecast to local-language alert to citizen report to model update, in one run."

**Status: met.** One run of `python -m scripts.e2e`, 24 Nov 2026 05:22 UTC, 190.9 s on this laptop.

**The story.** The run replays 19 Aug 2025, a real Mumbai flood day: the labels hold floods in 10 wards that day. It is a TEST hindcast:
- Every message is marked TEST.
- The forecast uses only model runs that existed at the issue time (Stage 7).
- The operator acts as on that night. Ward F-N (F/North: Sion, Matunga, King's Circle) carries the story.

## The run

| # | Step | As at | Stage | What happened | Seconds |
| ---: | --- | --- | --- | --- | ---: |
| 1 | forecast | 18 Aug 2025 00:00 IST | Stages 4-7, 11 | run e2e-20250819-lead1d: {'red': 24}; F-N p=0.9724 red | 0.68 |
| 2 | alert rules | 18 Aug 2025 00:00 IST | Stage 13 | 0 sent at once, 24 waiting | 0.07 |
| 3 | operator approves | 18 Aug 2025 00:30 IST | Stage 22 | approved flood-F-N-20250819-747726 (red: red alert; ward over its false-alarm target); rejected 23 others; delivery {'cap sent': 1, 'sms sent': 3, 'webpush sent': 1} in 0.18 s; reach 4 of 4 + CAP feed True | 0.54 |
| 4 | local language | 18 Aug 2025 00:30 IST | Stage 16 | mr: रेड अलर्ट: एफ/उत्तर विभाग (माटुंगा) येथे पाणी साचण्याची शक्यता; hi: रेड अलर्ट: एफ/उत्तर वार्ड (माटुंगा) में जलभराव की आशंका; cards and Marathi speech in data/e2e/alert | 3.80 |
| 5 | citizen reports | 19 Aug 2025 19:00 IST | Stage 19 | 3 reports in F-N, scores 0.85, 0.88, 0.81; photo metadata tags left: [0] | 0.16 |
| 6 | operator validates | 19 Aug 2025 19:30 IST | Stage 19 | 3 reports validated by e2e-operator (password and code) | 0.20 |
| 7 | feedback cycle | after the event | Stage 20, sandbox | 1 new label(s); rule verdict: keep current (Brier score 0.0027 against 0.0027: not lower by 0.002) | 184.32 |
| 8 | model update (drill) | after the event | Stages 15, 20, sandbox | sandbox flood v1 -> v2 by e2e-operator; F-N p 0.9724 -> 0.9724; 0 wards changed | 0.43 |

Steps add up to 190.2 s. The feedback cycle is 184 s of it: it builds the inputs for every ward and day of nine monsoons (2005, 2017, 2019 to 2025) to check drift, and trains four models: current and candidate, each once on the years before 2024 and once on all labels.

Everything from the forecast to the citizen's phone takes about 1.3 s of computing:
- forecast run, rules, approval and delivery;
- the delivery service alone took 0.18 s for the CAP feed, 3 SMS and 1 web push.

In real use the operator's decision is the delay; the computing is not.

**Public API response times.** These are the calls a citizen's phone or the map makes, measured after the run. Each was called 20 times in-process, after one warm-up call, so network time is not included.

| Call | Median (ms) | Slowest (ms) |
| --- | ---: | ---: |
| GET /v1/wards (map, 24 wards) | 49.3 | 77.9 |
| GET /v1/risk (one place) | 13.5 | 26.8 |
| GET /v1/alerts | 9.9 | 11.2 |
| GET /v1/alerts/{id}/text (mr) | 9.6 | 12.5 |
| GET /v1/alerts/{id}/cap | 13.5 | 31.3 |
| GET /v1/ask (Marathi risk question) | 14.0 | 22.5 |

## What people received

- **SMS in Marathi**, simulated gateway (+91 •••••• 0301, 3 UCS-2 segments):

  > चाचणी संदेश. कोणतीही कृती करू नका. रेड अलर्ट: एफ/उत्तर विभाग (माटुंगा) येथे पाणी साचण्याची शक्यता. मंगळवार 19 ऑगस्ट, मध्यरात्री पर्यंत. आपत्कालीन 112 - BMC आपत्ती हेल्पलाइन 1916.

- **Web push in Hindi**, encrypted (RFC 8291) and signed (VAPID), received and decrypted by the stand-in push service:

  > **TEST · रेड अलर्ट · एफ/उत्तर वार्ड (माटुंगा)**
  > मंगलवार 19 अगस्त, आधी रात तक. अगर घर में पानी घुसने लगे, तो लोगों, कागज़ात और दवाइयों को ऊपरी मंज़िल या नज़दीकी आश्रय स्थल पर ले जाएँ। बाढ़ के पानी में पैदल न चलें और गाड़ी न चलाएँ।

- **The CAP feed** lists the alert, signed (Ed25519).
- **Reach** on the console: 4 of 4 subscribers. That counts every demo subscriber following the ward: webpush 1/1, sms 3/3.

Picture cards in Marathi and Hindi and the Marathi speech are in `data/e2e/alert/`. Making the speech took 3.76 s. The first time after the program starts it takes about 30 s, because the MMS-TTS model loads.

The Hindi and Marathi templates have not been reviewed by a native speaker (Stage 16). That is why only TEST alerts go out in them.

## Why the operator had to approve

- **The forecast:** the day-ahead run put all 24 wards at red 24. F-N had p = 0.9724, with high trust.
- **The rules:** they held every draft. The reasons were red alert; ward over its false-alarm target.
- **The operator:** approved flood-F-N-20250819-747726 and rejected the 23 others with a reason. The end-to-end run carries one ward; on the real night most of them flooded.

This is the Stage 5 flood model's known fault: it has no wet-day examples without flooding, so it over-warns on any heavy-rain day. Every ward is over its false-alarm target, so a person sees every flood alert before it goes out.

## Reports and the model update

- **Reports:** 3 TEST reports of flooding in F-N on the evening of 19 Aug, one with a photo.
  - They scored 0.85, 0.88, 0.81 (flood run, neighbours, known flooding spots, evidence, timeliness).
  - The photo was re-encoded with no metadata left.
  - The operator validated all three, with password and code.
- **Feedback cycle** (Stage 20, `--include-test`, sandbox): 1 new ward-day label. The model in use got it right (Brier 0.0008).
  - Drift, PSI of each input, 2025 against earlier monsoons: rain_overnight_mm 0.143, rain_today_mm 0.127, rain_prior3_mm 0.155, tide_high_m 0.066. Under 0.1 is stable; 0.1 to 0.2 is worth a look.
  - Current against candidate on the held-out 2024-2025 labels: hits 16 and 16, Brier 0.0027 and 0.0027.
  - **The rule said: keep current** (Brier score 0.0027 against 0.0027: not lower by 0.002).
- **Drill promotion,** rule bypassed, in the sandbox only:
  - The operator logged in again. The candidate became sandbox version 2 (from 1), tagged as a drill.
  - The same forecast was run again with it: flood_xgb v1 → flood_xgb v2, F-N p 0.9724 → 0.9724, 0 wards changed.

**What this shows.** The update path works end to end: report, validation, label, retraining, versioned model, new run. It also shows why nothing changed. Reports that agree with floods the labels already hold teach the model nothing. The rule is right to keep the current model.

Labels that would change it are reports of **no flooding** on heavy-rain days. These are the hard negatives the flood model lacks. They can only come from real people in a real monsoon, so this run does not invent them.

## What stays separate

- **The sandbox:** a copy of the flood model and an empty MLflow store in `data/e2e/sandbox/`. The model in use, `data/mlflow/` and `data/feedback/` are untouched, so TEST labels never train the real model.
- **Report intake:** reports go through `reports.intake.submit`, the function behind `POST /v1/reports`, with the hindcast time. The API itself takes only reports from the last 48 hours.
- **Clean-up:** each run first removes the previous end-to-end run, which is everything with a run id starting `e2e-`, its reports and its operator. The operator is deleted at the end; the action log keeps what it did.

## Reproduce

```bash
python -m scripts.e2e --report docs/e2e.md     # about 3.5 minutes; the demo step e2e
```

Needs the demo's earlier steps: the 2025 rain and forecast archives, the trained flood model, the delivery keys, and the TTS model for speech.

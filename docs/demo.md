# Viva demo: 10 minutes (Stage 43)

What to run and what to show, in order. Everything is TEST. Start 15 minutes early.

## Before (15 minutes ahead)

```bash
# Docker Desktop running first
docker compose up -d db redis
source .venv/Scripts/activate
uvicorn api.main:app --port 8010                 # terminal 1: API + map, http://localhost:8010
python -m console                                # terminal 2: console, http://127.0.0.1:8020
python -m scripts.e2e2 --report docs/e2e2.md     # once: fresh numbers (5-35 s)
```

- Log in to the console (password + authenticator code) and leave it open.
- Phones, if they are part of the demo: both on USB, `adb reverse tcp:8010 tcp:8010` on each,
  the app open on phone A (vivo) with its cell saved and "Subscribe" done; phone B (Samsung)
  with the gateway running (`docs/status.md`). Without phones, show the end-to-end run instead
  (the drill row below).

## The ten minutes

| Min | Show | Say |
|---|---|---|
| 0–1 | The poster, or `docs/report_plan2.md` summary | Decision support, every alert TEST; IMD, NDMA and the state issue warnings. Two plans, 43 stages. |
| 1–3 | The map, http://localhost:8010: Mumbai wards, then the area switch to Sikkim and Wayanad | Risk per ward and per cell; hill areas are replays of real disaster days with only the data known then. |
| 3–4 | The command center (map → Command): safe places, walking routes, a glacial lake's burst what-if | South Lhonak 2023: the reported arrival at Chungthang (2.3 h) falls in the countdown window (2.0–7.9 h). |
| 4–5 | `docs/report_plan2.md`, "How well it warns" | Flood v2: 7 of 7 flood days on 10% of days (v1 62%). Landslide v2 warns almost every day: kept as a negative result. |
| 5–8 | **Drill.** With phones: `python -m drills run --ward K-W --level red --watch 5`. Phone A rings; tap "I need help". Without phones: `docs/e2e2.md`, steps 3–11 | Approved by the drill operator through the real 2FA approval; the phone decides from its own cell; no receipt in 3 minutes → SMS backup; replies in Marathi are read. |
| 8–9 | The console: the drill in "Active alerts" with its check-ins; "Calls for help"; "Reveal number" asks for a fresh code | Numbers stay masked; every reveal is logged. |
| 9–10 | The escape map on phone A ("Show the way"), or `docs/poster/escape.png` | Signed street map and route kept on the phone; works with no network. Limits: phones tested on the PC so far, one SIM, Hindi/Marathi not reviewed. |

## After

```bash
python -m drills cancel ALERT_ID --reason "viva over"     # if the drill is still active
python -m drills report ALERT_ID                          # docs/drills/drill-ALERT_ID.md
```

## If something fails

- **Map blank:** the API is not on 8010, or `web/dist` is not built (`cd web && npm run build`).
- **Console refuses the code:** the PC clock is off (the 2026-12-09 Firebase error was the same
  cause): turn on automatic time.
- **Drill says "codes for now are used: wait 30 s":** a drill or the end-to-end run just used the
  drill operator's code; wait for the next 30 s step.
- **Phone does not ring:** check notifications, full-screen and "rings on silent" on the main
  screen; pull with "Check now" to see the reason.

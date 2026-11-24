"""The end-to-end run's record (data/e2e/e2e.json) as a Markdown report (Stage 23)."""

from datetime import datetime


def _f(x, digits: int = 4) -> str:
    if x is None or x != x:  # None or NaN
        return "–"
    return f"{x:.{digits}f}" if isinstance(x, float) else str(x)


def markdown(r: dict, missing: list[str]) -> str:
    steps = r["steps"]
    work = sum(s["seconds"] for s in steps)
    approve, received, cycle, update = r["approve"], r["received"], r["cycle"], r["update"]
    reach = approve["reach"]
    sms, push = received.get("sms") or {}, (received.get("push") or [{}])[0]
    by_channel = ", ".join(
        f"{c} {v['reached']}/{v['subscribers']}" for c, v in reach["channels"].items()
    )
    levels = ", ".join(f"{k} {v}" for k, v in r["forecast"]["levels"].items())
    scores = ", ".join(f"{v:.2f}" for v in r["reports"]["scores"].values())
    cycle_seconds = next(s["seconds"] for s in steps if s["step"] == "feedback cycle")
    started = (
        r["started"]
        if isinstance(r["started"], datetime)
        else datetime.fromisoformat(str(r["started"]))
    )
    lines = [
        "# End-to-end run (Stage 23)",
        "",
        'Plan: "End-to-end demo, measured timings, report, poster or paper." Done when: '
        '"Forecast to local-language alert to citizen report to model update, in one run."',
        "",
        f"**Status: {'met' if not missing else 'not met: ' + '; '.join(missing)}.** One run "
        f"of `python -m scripts.e2e`, {started:%d %b %Y %H:%M} UTC, {r['total_seconds']} s on "
        "this laptop.",
        "",
        "**The story.** The run replays 19 Aug 2025, a real Mumbai flood day: the labels hold "
        "floods in 10 wards that day. It is a TEST hindcast:",
        "- Every message is marked TEST.",
        "- The forecast uses only model runs that existed at the issue time (Stage 7).",
        f"- The operator acts as on that night. Ward {r['ward']} (F/North: Sion, Matunga, "
        "King's Circle) carries the story.",
        "",
        "## The run",
        "",
        "| # | Step | As at | Stage | What happened | Seconds |",
        "| ---: | --- | --- | --- | --- | ---: |",
    ]
    for n, s in enumerate(steps, start=1):
        what = "; ".join(s["done"]).replace("|", "/")
        lines.append(
            f"| {n} | {s['step']} | {s['story_at'] or 'after the event'} | {s['stage']} | "
            f"{what} | {s['seconds']:.2f} |"
        )
    lines += [
        "",
        f"Steps add up to {work:.1f} s. The feedback cycle is "
        f"{cycle_seconds:.0f} s of it: "
        "it builds the inputs for every ward and day of nine monsoons (2005, 2017, 2019 to "
        "2025) to check drift, and trains four models: current and candidate, each once on "
        "the years before 2024 and once on all labels.",
        "",
        "Everything from the forecast to the citizen's phone takes about "
        f"{sum(s['seconds'] for s in steps[:3]):.1f} s of computing:",
        "- forecast run, rules, approval and delivery;",
        "- the delivery service alone took "
        f"{approve['delivery_seconds']} s for the CAP feed, "
        f"{approve['delivery'].get('sms sent', 0)} SMS and "
        f"{approve['delivery'].get('webpush sent', 0)} web push.",
        "",
        "In real use the operator's decision is the delay; the computing is not.",
        "",
    ]
    latency = r.get("api_latency") or {}
    if latency:
        lines += [
            "**Public API response times.** These are the calls a citizen's phone or the map "
            "makes, measured after the run. Each was called 20 times in-process, after one "
            "warm-up call, so network time is not included.",
            "",
            "| Call | Median (ms) | Slowest (ms) |",
            "| --- | ---: | ---: |",
        ]
        lines += [f"| {name} | {v['median_ms']} | {v['max_ms']} |" for name, v in latency.items()]
        lines.append("")
    lines += [
        "## What people received",
        "",
        f"- **SMS in Marathi**, simulated gateway ({sms.get('to')}, {sms.get('segments')} "
        f"{sms.get('encoding')} segments):",
        "",
        f"  > {sms.get('text', '–')}",
        "",
        "- **Web push in Hindi**, encrypted (RFC 8291) and signed (VAPID), received and "
        "decrypted by the stand-in push service:",
        "",
        f"  > **{push.get('title', '–')}**",
        f"  > {push.get('body', '–')}",
        "",
        "- **The CAP feed** lists the alert, signed (Ed25519).",
        f"- **Reach** on the console: {reach['reached']} of {reach['subscribers']} "
        "subscribers. That counts every demo subscriber following the ward: "
        f"{by_channel}.",
        "",
        "Picture cards in Marathi and Hindi and the Marathi speech are in `data/e2e/alert/`. "
        f"Making the speech took {r['language']['audio_seconds_to_make']} s. The first time "
        "after the program starts it takes about 30 s, because the MMS-TTS model loads.",
        "",
        "The Hindi and Marathi templates have not been reviewed by a native speaker (Stage 16). "
        "That is why only TEST alerts go out in them.",
        "",
        "## Why the operator had to approve",
        "",
        f"- **The forecast:** the day-ahead run put all 24 wards at "
        f"{levels}. {r['ward']} "
        f"had p = {r['forecast']['ward_probability']}, with "
        f"{r['forecast']['ward_trust']} trust.",
        f"- **The rules:** they held every draft. The reasons were "
        f"{'; '.join(r['alerts']['reasons'])}.",
        f"- **The operator:** approved {approve['alert_id']} and rejected the "
        f"{approve['rejected_others']} others with a reason. The end-to-end run carries one "
        "ward; on the real night most of them flooded.",
        "",
        "This is the Stage 5 flood model's known fault: it has no wet-day examples without "
        "flooding, so it over-warns on any heavy-rain day. Every ward is over its false-alarm "
        "target, so a person sees every flood alert before it goes out.",
        "",
        "## Reports and the model update",
        "",
        f"- **Reports:** {len(r['reports']['ids'])} TEST reports of flooding in "
        f"{r['ward']} on the evening of 19 Aug, one with a photo.",
        f"  - They scored {scores} "
        "(flood run, neighbours, known flooding spots, evidence, timeliness).",
        "  - The photo was re-encoded with no metadata left.",
        "  - The operator validated all three, with password and code.",
        f"- **Feedback cycle** (Stage 20, `--include-test`, sandbox): {cycle['new_labels']} new "
        f"ward-day label. The model in use got it right "
        f"(Brier {_f(cycle['compare'].get('brier'))}).",
        "  - Drift, PSI of each input, 2025 against earlier monsoons: "
        + ", ".join(f"{k} {v}" for k, v in cycle["drift"].items())
        + ". Under 0.1 is stable; 0.1 to 0.2 is worth a look.",
        "  - Current against candidate on the held-out 2024-2025 labels: hits "
        f"{cycle['current']['hits']} and {cycle['candidate']['hits']}, Brier "
        f"{_f(cycle['current']['brier'])} and {_f(cycle['candidate']['brier'])}.",
        f"  - **The rule said: {cycle['verdict']}** ({'; '.join(cycle['reasons'])}).",
        "- **Drill promotion,** rule bypassed, in the sandbox only:",
        f"  - The operator logged in again. The candidate became sandbox version "
        f"{update['sandbox_versions'][1]} (from {update['sandbox_versions'][0]}), tagged as a "
        "drill.",
        f"  - The same forecast was run again with it: {update['model_before']} → "
        f"{update['model_after']}, {r['ward']} p {update['ward_before']} → "
        f"{update['ward_after']}, {update['wards_changed']} wards changed.",
        "",
        "**What this shows.** The update path works end to end: report, validation, label, "
        "retraining, versioned model, new run. It also shows why nothing changed. Reports that "
        "agree with floods the labels already hold teach the model nothing. The rule is right "
        "to keep the current model.",
        "",
        "Labels that would change it are reports of **no flooding** on heavy-rain days. These "
        "are the hard negatives the flood model lacks. They can only come from real people in "
        "a real monsoon, so this run does not invent them.",
        "",
        "## What stays separate",
        "",
        "- **The sandbox:** a copy of the flood model and an empty MLflow store in "
        "`data/e2e/sandbox/`. The model in use, `data/mlflow/` and `data/feedback/` are "
        "untouched, so TEST labels never train the real model.",
        "- **Report intake:** reports go through `reports.intake.submit`, the function behind "
        "`POST /v1/reports`, with the hindcast time. The API itself takes only reports from "
        "the last 48 hours.",
        "- **Clean-up:** each run first removes the previous end-to-end run, which is everything "
        "with a run id starting `e2e-`, its reports and its operator. The operator is deleted "
        "at the end; the action log keeps what it did.",
        "",
        "## Reproduce",
        "",
        "```bash",
        "python -m scripts.e2e --report docs/e2e.md     # about 3.5 minutes; the demo step e2e",
        "```",
        "",
        "Needs the demo's earlier steps: the 2025 rain and forecast archives, the trained flood "
        "model, the delivery keys, and the TTS model for speech.",
        "",
    ]
    return "\n".join(lines)

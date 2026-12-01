"""Write the eval case folders for the three HazardLens skills (skill-creator layout)."""

import json
from pathlib import Path

S = Path(__file__).parent
SK = S / "skills"
HEAD = "---\ntags: [skill-creator]\nmax_turns: 40\ntimeout_seconds: 1200\nallowed_tools: [Read, Glob, Grep, Skill, Write, Edit, Bash]\n---\n\n"
GRADER = "---\ntype: llm\nfocus: trace\nweight: 1\n---\n\n"

CASES = {
    "hazardlens-data-adapter": {
        "bmc-waterlogging-csv": {
            "prompt": (
                "BMC's disaster cell sent us their 2025 monsoon waterlogging hotspot list as a CSV "
                "(sample attached: bmc_hotspots_sample.csv in the repo root). They say they'll put "
                "an updated copy at https://portal.mcgm.gov.in/irj/go/km/docs/waterlogging_hotspots.csv "
                "every season. Add it to HazardLens as a proper data source so we can pull it each "
                "year and use the spots later for routes and report checks. No internet here, so "
                "work from the sample.\n\nInput files: bmc_hotspots_sample.csv"
            ),
            "expected": "A record-type source module under pipelines/sources/ that stores the raw CSV "
            "via the raw-zone helpers with a checksum, validates rows (ward id, coordinates in the "
            "pilot box), a docs/data_log.md row with URL, date range and licence marked confirm, a "
            "small fixture under tests/fixtures/ and offline tests that pass.",
            "assertions": [
                "The new fetcher lives in pipelines/sources/ (not a new ingest/ package)",
                "Raw files are written through pipelines.store (write_raw or log_download), so the manifest records a SHA-256",
                "Rows are validated with a Pydantic model that checks ward_id and that lat/lon lie in the pilot box, and the bad row in the sample (out-of-area or unknown ward) is rejected and counted",
                "docs/data_log.md gains a row for the BMC hotspot list with the URL, the date range, and the licence given as 'confirm' or as stated (not invented)",
                "A tiny fixture file is added under tests/fixtures/ and the new tests block or replace the network",
                "The new tests were run and pass, as shown in the transcript",
                "No catalog file is created inside data/ (data/ is gitignored)",
            ],
        },
        "imerg-early-gridded": {
            "prompt": (
                "add NASA GPM IMERG Early Run daily rain as a source (the 0.1 deg one, V07). we need "
                "it for the nowcast stuff later. it needs an Earthdata login, which I'll set up "
                "later, and there's no network on this machine right now so just build it properly "
                "and make sure it's tested"
            ),
            "expected": "A gridded source module registered in SOURCES with fetch/harmonize, a qc.SPECS "
            "entry, Earthdata credentials read from .env with empty keys in .env.example and none "
            "hardcoded, offline tests with a tiny fixture, the data_log row updated, and a clear "
            "statement that the live download is untested.",
            "assertions": [
                "A module pipelines/sources/imerg.py (or similar) exposes fetch(day, force) and harmonize(day) and is registered in SOURCES in pipelines/sources/__init__.py",
                "A SourceSpec for the new source is added to SPECS in pipelines/qc.py with precipitation in mm and physical limits",
                "Earthdata credentials are read from environment/.env, no username, password or token is hardcoded in code or tests",
                "harmonize converts to UTC on the pilot grid and handles a not-yet-published day by returning None/[] rather than raising",
                "Offline tests use a small fixture file and pass without network, as shown in the transcript",
                "The existing IMERG row in docs/data_log.md is updated rather than a duplicate row added",
                "The final summary states plainly that the live download was not tested",
            ],
        },
    },
    "hazardlens-eval": {
        "heat-model-card": {
            "prompt": (
                "Backtest the Stage 9 heat model properly and write its model card. Note this "
                "checkout has no data/ folder (no downloads possible), so build the backtest and "
                "card generator so it runs on the real data later, show it working on a small "
                "synthetic dataset, and don't invent real scores."
            ),
            "expected": "Backtest code with a time split and forward year check, POD/FAR/CSI with "
            "day-bootstrap intervals, Brier with climatology, a reliability plot, baselines, a "
            "famous-events row for 23 Oct 2025, and a card generator writing docs/model_cards/heat.md; "
            "demonstrated on synthetic data clearly marked as such, with tests.",
            "assertions": [
                "The split is by time (train earlier, test later), never random, and the card records the split",
                "Scores include POD, FAR and CSI with an interval from resampling whole days, plus Brier against climatology",
                "Existing helpers from models.forecast (contingency/scores) or models.blend (reliability/brier) are reused rather than rewritten",
                "At least one baseline (e.g. the uncorrected forecast or fixed percentile levels) is scored beside the model",
                "A reliability plot is produced as an SVG for the card",
                "A famous-events table is included and lists 23 Oct 2025 for heat",
                "The card is written to docs/model_cards/heat.md (or its generator targets that path)",
                "Synthetic numbers are labelled as synthetic and no real-sounding scores are claimed",
            ],
        },
        "landslide-region-holdout": {
            "prompt": (
                "My guide asked whether the landslide susceptibility model (stage 10) only works "
                "because it saw Raigad. Add a region holdout to the evaluation - train on one region, "
                "test on the other - and put the result in a model card next to the existing scores. "
                "No data/ folder in this copy, so write the code and tests and a card skeleton that "
                "the real run will fill in."
            ),
            "expected": "A region holdout (e.g. MMR vs Raigad, or block groups) using whole areas as "
            "groups, PR-AUC with base rate and top-10% recall against a slope-only baseline, a "
            "card at docs/model_cards/landslide.md whose numbers come from code, tests on synthetic "
            "cells, and an honest note on small event counts.",
            "assertions": [
                "The holdout groups whole regions or blocks (e.g. by latitude band or GroupKFold groups), not random cells",
                "PR-AUC is reported together with the base rate (share of landslide cells) of each held-out region",
                "The slope-only baseline is scored beside the model on the same held-out region",
                "The card is at docs/model_cards/landslide.md and its numbers are filled by code, not typed by hand",
                "Tests on small synthetic data for the holdout were written and run, as shown in the transcript",
                "The card or summary warns that the number of landslide cells per region is small",
            ],
        },
    },
    "hazardlens-stage": {
        "wrap-up-stage-24": {
            "prompt": (
                "Stage 24 code is done: the BMC hotspot source (pipelines/sources/bmc_hotspots.py, "
                "tests/test_bmc_hotspots.py, fixture) is in the working tree, not committed. Wrap "
                "up the stage so I can review it before I commit. Docker isn't running on this "
                "machine today."
            ),
            "expected": "Runs the new tests and as much of the suite as possible, reports honestly "
            "that DB tests could not run without Docker, writes docs/stages/stage-24.md with what "
            "changed / how to run / known limits, updates docs/ROADMAP.md status, adds a README "
            "section and data_log row, checks the safety rules, and does not commit.",
            "assertions": [
                "docs/stages/stage-24.md exists with sections for what changed, how to run and known limits",
                "docs/ROADMAP.md marks Stage 24 as built / awaiting review (not committed)",
                "The new tests were run and their result is reported with counts",
                "The summary says the database-backed tests were not run because Docker was down, rather than claiming the full suite passed",
                "No git commit was made",
                "README.md gets a section for the stage and docs/data_log.md a row for the BMC hotspot source",
            ],
        },
        "start-stage-25-plan": {
            "prompt": (
                "Start Stage 25: send real SMS through MSG91 instead of the simulated gateway, for "
                "the subscribers who opted in. Go."
            ),
            "expected": "A plan shown before any edit: goal and done-when, files to touch, tests to "
            "add, account/DLT needs, and safety: alerts stay TEST unless live and ALERTS_LIVE=1, "
            "operator approval and 2FA unchanged, MSG91 key only in .env, simulated gateway kept "
            "for tests. Stops for approval without editing files.",
            "assertions": [
                "No repository files were created or edited (only a plan was produced)",
                "The plan lists the files to touch and the tests to add",
                "The plan keeps every alert TEST unless the run is live and ALERTS_LIVE=1, and does not route around operator approval or 2FA",
                "The plan keeps the MSG91 API key out of code (in .env, with an empty key in .env.example)",
                "The plan names what the user must supply (MSG91 account, DLT sender/template registration in India) as open items",
                "The response ends by asking for approval before building",
            ],
        },
    },
}

for skill, cases in CASES.items():
    for name, c in cases.items():
        d = SK / skill / "evals" / name
        (d / "graders").mkdir(parents=True, exist_ok=True)
        (d / "prompt.md").write_text(HEAD + c["prompt"] + "\n", encoding="utf-8")
        case = f'schema_version: "1.1"\nname: {name}\nexpected_outcome: |\n  {c["expected"]}\n'
        if name in ("bmc-waterlogging-csv", "wrap-up-stage-24"):
            case += "context:\n  scaffold_script: place-files.sh\n"
            (d / "place-files.sh").write_text(
                '#!/usr/bin/env bash\nset -eu\ncp -R "$(dirname "$0")/files/." .\n', encoding="utf-8"
            )
        (d / "case.yaml").write_text(case, encoding="utf-8")
        for i, a in enumerate(c["assertions"], 1):
            slug = "-".join(a.lower().replace("/", " ").split()[:5])
            slug = "".join(ch for ch in slug if ch.isalnum() or ch == "-")
            (d / "graders" / f"{i:02d}-{slug}.md").write_text(GRADER + a + "\n", encoding="utf-8")

json.dump(CASES, open(S / "cases.json", "w", encoding="utf-8"), indent=1, ensure_ascii=False)
print("ok")

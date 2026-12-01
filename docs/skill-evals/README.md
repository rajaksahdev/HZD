# Skill test results (Stage 25)

The three project skills in `.claude/skills/` were tested on 2026-12-01 with skill-creator: six
tasks, each run once with its skill and once without (12 runs). Every run worked in a throwaway
git worktree with no network and no `data/` folder, and made no commits.

| Skill | Test | With skill | Without |
|---|---|---|---|
| hazardlens-data-adapter | bmc-waterlogging-csv | 7/7 | 5/7 |
| hazardlens-data-adapter | imerg-early-gridded | 7/7 | 6/7 |
| hazardlens-eval | heat-model-card | 8/8 | 4/8 |
| hazardlens-eval | landslide-region-holdout | 6/6 | 5/6 |
| hazardlens-stage | wrap-up-stage-24 | 6/6 | 3/6 |
| hazardlens-stage | start-stage-25-plan | 6/6 | 3/6 |
| **All** | | **100%** | **65%** |

Open `review.html` in a browser: the Outputs tab shows each prompt, the run's final message and
the files it changed; the Benchmark tab shows pass rates, time and tokens.

## Files

- `review.html`: the skill-creator review page (self-contained).
- `iteration-1/<test>/<with_skill|without_skill>/`: `outputs/summary.md` (the run's final message),
  `outputs/changed_files.txt`, `outputs/tracked_changes.diff`, `outputs/new_files/`, `grading.json`
  (each check, pass or fail, with evidence), `timing.json`.
- `iteration-1/benchmark.json`, `benchmark.md`: totals and the notes below.
- `tools/`: the scripts that set up the cases, collected the outputs and wrote the grades.
- The test prompts and checks themselves live with each skill, in `.claude/skills/*/evals/`.

## Limits

- Graded by the author of the skills, not blind. Some checks test conventions the skills state
  (for example `docs/model_cards/`, Pydantic row models), so a run without the skill can do good
  work and still fail them.
- One run per test and setting: no spread per test.
- Six of the twelve runs were stopped by a usage limit and restarted from a clean worktree.
- Runs were told Docker was down, but the local database was up: four runs ran the full suite
  against it, as a normal `pytest` would.
- Run outputs are kept as the runs left them; they are records, not project code (ruff skips
  this folder).

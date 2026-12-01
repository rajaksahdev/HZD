# Stage 25: Project skills

Date: 2026-12-01 · Status: committed (hash in docs/ROADMAP.md, Stage 24)

## What changed

- `.claude/skills/hazardlens-data-adapter/`: how to add a data source (fetcher in
  `pipelines/sources/`, raw store with SHA-256, catalogue row, schema checks, offline tests with a
  tiny fixture).
- `.claude/skills/hazardlens-eval/`: how to backtest a model and write its card in
  `docs/model_cards/` (time split, region holdout, POD/FAR/CSI/PR-AUC/Brier with day-bootstrap
  intervals, reliability plot, baselines, famous events, MLflow).
- `.claude/skills/hazardlens-stage/`: how to run a stage (plan and wait, small steps, safety
  rules, full tests, stage note, roadmap, commit after OK).
- Each skill has two test cases in `evals/`; results in `docs/skill-evals/`.
- `pyproject.toml`: ruff skips `docs/skill-evals` and `.claude/skills`, whose files are records
  and fixtures.

## How to run

Claude Code loads the skills from `.claude/skills/` when working in this repo. To rerun the tests
from the skill folder: `claude plugin eval . --allow-tools Write,Edit,Bash --scaffold`.

## Tests

With the skill 100% of checks passed, without 65% (12 runs); see `docs/skill-evals/README.md`.
No project code changed, so the project test suite was not affected.

## Known limits

- The data-adapter skill still names `docs/data_log.md` as the catalogue; Stage 27 moves the
  catalogue to a committed `catalog.yaml` and must update the skill.
- Graded by the skills' author, one run per test.

## Next

Stage 24: CLAUDE.md and docs/ROADMAP.md.

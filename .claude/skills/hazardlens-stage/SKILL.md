---
name: hazardlens-stage
description: How to run and finish a HazardLens stage (Stage 24 onwards) - plan first and wait for approval, build in small steps, keep the full test suite green with Docker up, keep the safety rules (every alert TEST, Ed25519 signing, operator approval with 2FA, no hardcoded secrets), then update docs/ROADMAP.md, write docs/stages/stage-XX.md and the README section, and commit only after the user says OK. Use this whenever the user says "start/continue/finish/wrap up stage N", "next stage", "close out this stage", "write the stage note", "update the roadmap", or asks to commit stage work in the HazardLens repo.
---

# Running a HazardLens stage

A stage is one reviewable unit of the project: a plan the user agreed to, code with tests, and
documents someone else can follow. The user reviews and commits stage by stage, so each one
must be complete, honest about its limits, and must not break anything earlier stages built.

## 0. Orient (every time, even mid-stage)

- `git status --short` and `git log --oneline -5`: what is committed, what is in progress.
  Uncommitted files from another piece of work are not yours: never sweep them in.
- Read `CLAUDE.md`, the stage's row in `docs/ROADMAP.md`, and the previous
  `docs/stages/stage-XX.md` for its known limits (they are often this stage's starting point).
- Find the topic docs that this stage touches (`docs/<topic>.md`, README section).

## 1. Plan first, then wait

Show the user, before editing any file:

1. **Goal and done-when**: what will be true at the end, checkable.
2. **Files to touch**: new and changed, one line each on why.
3. **Tests to add**: names and what each proves; which existing tests could be affected.
4. **Data, accounts, downloads**: sizes, rate limits, anything the user must supply.
5. **Risks and open questions**: choices that are the user's to make.

Use plan mode if available. Do not edit until the user approves. If the stage turns out to need
something the plan did not cover (a schema change, a new dependency, a migration), stop and say
so rather than widening the scope quietly.

## 2. Build in small steps

- One concern at a time: module, then its tests, then wiring (API, map, demo), then docs. Run
  the relevant tests after each step.
- Follow the repo rules: modules exchange the Pydantic models in `api/schemas.py`; changing one
  means bumping `SCHEMA_VERSION` with a note; training splits are by time, never random;
  settings come from `api.config.settings` / `.env`.
- New data source: use the `hazardlens-data-adapter` skill. New or retrained model, scores,
  model card: use the `hazardlens-eval` skill.
- New packages: `python -m uv pip install --python .venv <pkg>`, then add them to
  `requirements.txt` and the lock.
- A step worth showing in the demo gets a step in `scripts/demo.py` (skipped when already built).

## 3. Safety rules (non-negotiable; check them against the diff)

- **Every alert stays TEST.** Messages are TEST unless the run is live and `ALERTS_LIVE=1`.
  Do not set it, default it, or add a path around it. Demo, replay, drill and hindcast runs are
  TEST, and TEST data never trains the real model (use a sandbox, as `scripts/e2e.py` does).
- **Never weaken Ed25519 signing.** `alerts/keys.py` signs the canonical JSON; receivers check
  `key_id`, signature, sequence and expiry. No unsigned path, no skipped verification, no
  test-only bypass in production code. The private key is read only by the engine and console,
  never by the public API.
- **Never weaken operator approval and 2FA.** Holds for red, low trust and wards over their
  false-alarm target stay; approve/cancel/validate/promote need password + TOTP
  (`alerts/operators.py`), and the console needs both factors within 5 minutes
  (`console/auth.py`). Every action, refused ones too, is logged.
- **No hardcoded secrets.** Keys live in `secrets/` (gitignored), values in `.env`; add empty
  keys to `.env.example`. Tests use generated or fake values. Before committing, scan the
  diff for tokens, passwords, phone numbers and emails.

## 4. Test the whole thing

```bash
# Docker Desktop must be running, or pytest hangs on the database tests
docker compose up -d db redis          # PostGIS + pgvector on 5433, Redis on 6379
source .venv/Scripts/activate          # Git Bash on Windows
pytest -q                              # the full suite, not only the new tests
ruff check . && ruff format --check .
```

All earlier tests must still pass. If one fails, find out why; never delete, skip or loosen a
test to get green. Report the real numbers ("301 passed in 6 min"), and failures with output.
If the stage touches the API or map, start them and look: `uvicorn api.main:app --port 8010`
(port 8000 is taken), map dev server with `API_URL=http://localhost:8010`, console on 8020.

## 5. Write it down

**`docs/stages/stage-XX.md`** (two-digit number), in this shape:

```markdown
# Stage XX: <title>
Date: <YYYY-MM-DD> · Status: built, awaiting OK | committed <hash>
## What changed      (bullets: modules, API/schema changes with version, map, demo step)
## How to run        (exact commands, ports, accounts or files the user must supply)
## Tests             (new tests and what they prove; full-suite result with counts and time)
## Results           (numbers, with the baseline beside them; link the topic doc)
## Known limits      (what is untested, simulated, unreviewed, or weaker than hoped)
## Next             (what the next stage should pick up)
```

**`docs/ROADMAP.md`**: set the stage's status (planned → in progress → built → committed
`<hash>`), and adjust later rows if this stage changed them, saying why.

Also: the README section for the stage (commands and a few honest bullets), the topic doc
(`docs/<topic>.md`), `docs/data_log.md` for any new source, and `CLAUDE.md` if commands,
ports or the folder map changed (keep it under 150 lines).

## 6. Hand over and commit

- Summarise for the user: what was built, test counts, how to see it, limits, and the exact
  files changed.
- **Commit only after the user says OK.** Then stage explicit paths (never `git add -A` or
  `git add .` while other work is uncommitted), and if the user wants small commits, split by
  concern (code + tests, wiring, docs), each passing tests on its own. Messages:
  `Stage XX: <what it does, in plain words>`.
- Don't push unless the user asks; the user usually pushes. Fill the hash into the stage note
  and ROADMAP afterwards (a small follow-up commit, or ask the user how they want it).

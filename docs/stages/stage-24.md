# Stage 24: Project memory and roadmap

Date: 2026-12-01 · Status: committed (see `docs/ROADMAP.md`)

## What changed

- `CLAUDE.md` (new, under 150 lines): purpose, status, Stages 0–23 one line each with commits,
  how to run (API on 8010, console on 127.0.0.1:8020), how to test, folder map, safety rules and
  the three accepted safety decisions (drill operator with an approval code, separate pack key,
  split replay MCP tools), repo rules, working notes.
- `docs/ROADMAP.md` (new): Stages 24–43 with status, what's needed from the user, date done.
- `docs/NEEDS_FROM_ME.md` (new): 12 external inputs, the stage that needs each, how to get it,
  where it goes; Earthdata listed as not needed.
- `README.md`: two lines at the top pointing to the two new files.
- No app code changed.

## How to run

Nothing to run. Read `CLAUDE.md` first in a new session.

## Tests

No new tests. Full suite with Docker up: see the commit report (expected 293 passed). Ruff
clean.

## Known limits

- The "how to get it" steps in `NEEDS_FROM_ME.md` come from general knowledge of those portals
  and are rechecked when each stage starts.
- `README.md` still uses port 8000 in its examples; `CLAUDE.md` gives 8010 for this machine.
- Stage 24's own commit hash can't be written inside its own commit; the next stage fills it in.

## Next

Stage 26: India grid (H3) and region packs.

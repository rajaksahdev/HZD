# Stage 43: Final demo and report

Date: 2026-12-09 · Status: built; **phone drill next** (the phone sitting for Stages 37-40)

## Plan accepted on 2026-12-09

The user said "go recommended" and took these choices:

1. **Order:** build the end-to-end run, report, poster, slides and runbook now; the phone drill
   with both phones comes in one sitting afterwards, and its numbers are filled in then.
2. **Demo story:** Mumbai, 19 Aug 2025, ward F-N (Sion, Matunga), plus the South Lhonak
   countdown for Sikkim.
3. **Report:** a new `docs/report_plan2.md`; `docs/report_final.md` points to it.
4. **Viva:** a slide deck; no fresh-clone test this time.

## What was built

- **`scripts/e2e2.py`:** one command, eleven links: cell risk (flood v2 on 19 Aug 2025), the
  lake countdown, a drill alert through the real approval, delivery to the region topic, two
  phones deciding from their own cells (and an altered copy rejected), the route pack and street
  map checked with the keys the app ships, check-ins, the SMS fallback at 2 min 50 s and
  3 min 05 s, a Marathi SMS reply read as help, the console views and the all-clear. It refuses
  to run while the real SMS bridge listens or texts are queued, records every row it makes in
  `data/e2e2/made.json` and removes them afterwards, and checks that no model file changed.
  Report: `docs/e2e2.md` (4.4 s of computing).
- **`scripts/report_tables.py`:** writes the report's score tables from
  `docs/model_cards/scoreboard.json`; a test fails if the report and the scoreboard drift apart.
- **`docs/report_plan2.md`**, **`docs/demo.md`** (10-minute viva runbook), the poster for both
  plans (`docs/poster/`, one A1 page) and the slides (`docs/slides/`).
- `scripts/demo.py` runs the new chain as its `e2e2` step when its inputs exist.

## What was found while building

- **A refused drill login left a draft behind.** `drills.run.start` and `update` stored the
  draft before signing in; a refusal ("codes for now are used") left a pending drill draft.
  The sign-in now comes first, and `_approve` rolls back before logging a refusal. Test:
  `test_a_refused_drill_login_leaves_no_draft`.
- **A cancel dated ahead burns codes.** Signing the all-clear at "start + 8 min" used up the
  drill operator's codes until then. The all-clear is signed on the real clock, and
  `drills.operator.ready_at` says when the next unused code comes; the run waits for it (up to
  30 s), as a person would. Test: `test_the_drill_operator_is_ready_once_an_unused_code_comes`.
- **A crashed run left rows.** The run now writes `made.json` as it goes, so a later run or
  `cleanup` removes them.

## Tests

797 collected: 795 passed, 2 skipped (Nepal, by design). New: `tests/test_e2e2.py` (20, no
database), `tests/test_report_tables.py` (4), two in `tests/test_after_alert.py`.
`tests/test_demo.py` lists the new `e2e2` step in the demo's order.

## Still to do

The phone sitting: the checklists of Stages 37-40 (alarm, own-cell targeting, walk test,
check-ins and SMS fallback on the real SIM), then the phone drill in `docs/drills.md`. Its
measured times go into "Phone drill results" in `docs/report_plan2.md`.

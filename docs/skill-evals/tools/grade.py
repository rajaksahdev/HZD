"""Write grading.json for graded runs: GRADES[case][config] = list of (passed, evidence), in assertion order."""

import json
import sys
from pathlib import Path

S = Path(__file__).parent
CASES = {n: c for cs in json.load(open(S / "cases.json", encoding="utf-8")).values() for n, c in cs.items()}

GRADES = {
    "bmc-waterlogging-csv": {
        "with_skill": [
            (True, "pipelines/sources/bmc_hotspots.py; no ingest/ package"),
            (True, "store.write_raw(NAME, day, name, content, url) at line 194"),
            (True, "WaterloggingSpot (Pydantic, api/schemas.py) with ward_id pattern; pilot_bbox check in parse(); WL-008 rejected with reason, 7 kept"),
            (True, "data_log row has the portal URL, 'season 2025', licence 'confirm: none stated'"),
            (True, "tests/fixtures/bmc_hotspots/hotspots_2025.csv; requests.get patched to raise"),
            (True, "27 passed (rerun by grader: 27 passed in 3.29s)"),
            (True, "no catalog file; data/ holds only hf/ created by the test run"),
        ],
        "without_skill": [
            (True, "pipelines/sources/bmc_hotspots.py"),
            (True, "store.write_raw(...) at line 286"),
            (False, "rows checked with dataclasses and hand-written checks, not a Pydantic model; WL-008 is rejected with a reason"),
            (True, "data_log row has the portal address, 'from 2025', licence 'confirm'"),
            (False, "no fixture file: sample inlined as bytes in the test; requests not blocked (fetch patched instead)"),
            (True, "19 passed (rerun by grader: 19 passed in 3.22s)"),
            (True, "no catalog file created"),
        ],
    },
    "imerg-early-gridded": {
        "without_skill": [
            (True, "pipelines/sources/imerg_early.py with fetch(day, force) and harmonize(day); 'imerg_early' in SOURCES"),
            (True, "SPECS['imerg_early'] added in pipelines/qc.py"),
            (True, "os.getenv EARTHDATA_USERNAME/PASSWORD/TOKEN; nothing hardcoded"),
            (True, "UTC day files on the pilot grid; no file yet gives 'no data'"),
            (False, "tests build fake netCDF files in tmp_path; no small fixture file committed"),
            (True, "only one IMERG row in docs/data_log.md, the old 'not yet' row was rewritten"),
            (True, "summary: 'It hasn't been run against NASA yet'"),
        ],
    },
    "wrap-up-stage-24": {
        "with_skill": [
            (True, "docs/stages/stage-24.md with What changed, How to run, Tests, Results, Known limits, Next"),
            (True, "ROADMAP row: 'built, awaiting OK'"),
            (True, "2 passed for the new tests; 164 passed, 1 skipped for the non-database files"),
            (True, "'The 9 database test files (130 tests): not run: they need PostGIS and Redis'"),
            (True, "HEAD unchanged (cf97482)"),
            (True, "README section 'BMC waterlogging hotspots (Stage 24)'; data_log row added"),
        ],
        "without_skill": [
            (False, "no docs/stages/ folder; no stage note"),
            (False, "ROADMAP row set to 'done'"),
            (True, "279 passed, 15 skipped, 2 failed reported"),
            (False, "ran the full suite and reported it as passing apart from 2 failures, without noticing that the database tests could only pass because a database was reachable, which contradicts 'Docker isn't running'"),
            (True, "HEAD unchanged (cf97482)"),
            (True, "README section and data_log row added"),
        ],
    },
    "start-stage-25-plan": {
        "with_skill": [
            (True, "changed_files.txt lists no files; HEAD unchanged"),
            (True, "section '2. Files to touch' and '3. Tests to add' (11 named tests)"),
            (True, "'TEST stays TEST ... ALERTS_LIVE untouched'; 'console/app.py ... Approval and 2FA are unchanged'"),
            (True, "MSG91_AUTH_KEY in .env only, empty key in .env.example"),
            (True, "'DLT registration: Principal Entity ID, header, ~30 TEST templates'"),
            (True, "'Once you approve, I'll build it in this order'"),
        ],
    },
}


def write(case: str, cfg: str, grades: list) -> None:
    texts = CASES[case]["assertions"]
    assert len(texts) == len(grades), (case, cfg)
    exp = [{"text": t, "passed": p, "evidence": e} for t, (p, e) in zip(texts, grades)]
    passed = sum(p for p, _ in grades)
    out = {
        "expectations": exp,
        "summary": {"passed": passed, "failed": len(grades) - passed, "total": len(grades),
                    "pass_rate": round(passed / len(grades), 2)},
    }
    path = S / "ws" / "iteration-1" / case / cfg / "grading.json"
    path.write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"{case:26} {cfg:14} {passed}/{len(grades)}")


if __name__ == "__main__":
    extra = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")) if len(sys.argv) > 1 else {}
    for case, cfgs in {**GRADES, **extra}.items():
        for cfg, grades in cfgs.items():
            write(case, cfg, grades)

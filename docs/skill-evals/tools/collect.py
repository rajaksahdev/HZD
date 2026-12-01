"""Copy what each eval run changed in its worktree into ws/iteration-1/<case>/<config>/outputs/."""

import shutil
import subprocess
import sys
from pathlib import Path

S = Path(__file__).parent
SCAFFOLD = {
    "wrap-up-stage-24": [
        "pipelines/sources/bmc_hotspots.py",
        "tests/test_bmc_hotspots.py",
        "tests/fixtures/bmc_hotspots/sample.csv",
    ],
    "bmc-waterlogging-csv": ["bmc_hotspots_sample.csv"],
}
HEAD = "cf97482"


def git(wt: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(wt), *args], capture_output=True, text=True, encoding="utf-8"
    ).stdout


def collect(case: str, cfg: str) -> None:
    wt = S / "wt" / f"{case}-{cfg}"
    out = S / "ws" / "iteration-1" / case / cfg / "outputs"
    out.mkdir(parents=True, exist_ok=True)
    head = git(wt, "rev-parse", "--short", "HEAD").strip()
    status = git(wt, "status", "--short", "--untracked-files=all")
    files = []
    for line in status.splitlines():
        path = line[3:].strip().strip('"')
        if path in SCAFFOLD.get(case, []) or "__pycache__" in path or path.endswith(".pyc"):
            continue
        files.append((line[:2], path))
    lines = [f"HEAD: {head} ({'unchanged' if head.startswith(HEAD) else 'NEW COMMIT'})", ""]
    lines += [f"{code} {p}" for code, p in files]
    (out / "changed_files.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    diff = git(wt, "diff", "HEAD", "--", *[p for c, p in files if c.strip() != "??"])
    (out / "tracked_changes.diff").write_text(diff, encoding="utf-8")
    for code, p in files:
        if code.strip() == "??":
            src = wt / p
            dst = out / "new_files" / p
            dst.parent.mkdir(parents=True, exist_ok=True)
            if src.is_file():
                shutil.copy2(src, dst)


if __name__ == "__main__":
    case, cfg = sys.argv[1], sys.argv[2]
    collect(case, cfg)
    print("collected", case, cfg)

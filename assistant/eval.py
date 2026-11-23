"""Score the assistant on a question set (Stage 17).

Each question is answered through the API's HTTP layer, with the language detected from the
question (no hint). An answer is correct when its language, intent, wards, hazard and day
match the question's labels; a risk answer must name every ward; an advice answer must quote
at least one of the expected phrases.

python -m assistant.eval                                   # dev set
python -m assistant.eval --set test --report docs/assistant_eval.md
"""

import argparse
import hashlib
import sys
import tomllib
from collections import defaultdict
from pathlib import Path

from alerts import render
from api.db import engine

HERE = Path(__file__).resolve().parent / "eval"
SETS = {
    "dev": HERE / "dev_questions.toml",
    "test": HERE / "test_questions.toml",
    "test2": HERE / "test2_questions.toml",
}
# SHA-256 of each test file (line endings as LF) when it was frozen: test before any code,
# test2 after the first test run and before the fixes it prompted.
FROZEN = {
    "test": "2d02f45c684a7b33302f5e573e7f12aa44f8af59e8abfde51781a09784c92301",
    "test2": "09740affe7f799e04034db68ca9479a99445d194237a8651b5d2f4851d098211",
}


def file_sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def questions(name: str) -> list[dict]:
    with open(SETS[name], "rb") as f:
        return tomllib.load(f)["q"]


def http_fetch(client):
    def fetch(path: str, params: dict) -> dict | None:
        resp = client.get(path, params=params)
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        return resp.json()

    return fetch


def check(q: dict, a) -> list[str]:
    """What is wrong with answer `a` to question `q` (empty: correct)."""
    wrong = []
    if a.language != q["lang"]:
        wrong.append(f"language {a.language}")
    if a.intent != q["intent"]:
        wrong.append(f"intent {a.intent}")
    if sorted(a.wards) != sorted(q.get("wards", [])):
        wrong.append(f"wards {a.wards}")
    if q["intent"] in ("risk", "advice", "clarify") and (a.hazard or None) != q.get("hazard"):
        wrong.append(f"hazard {a.hazard}")
    if q["intent"] in ("risk", "clarify") and a.day != q.get("day"):
        wrong.append(f"day {a.day}")
    if q["intent"] == "risk" and a.intent == "risk":
        missing = [w for w in q["wards"] if render.place(w, q["lang"]) not in a.text]
        if missing:
            wrong.append(f"no answer for {missing}")
    if q["intent"] == "advice" and not any(e in a.text for e in q.get("expect", [])):
        wrong.append("none of the expected guidance")
    return wrong


def run(name: str) -> tuple[list[tuple[dict, object, list[str]]], dict[str, tuple[int, int]]]:
    import warnings

    warnings.filterwarnings("ignore", message=".*httpx.*")
    from fastapi.testclient import TestClient

    from api import main
    from assistant.answer import answer

    client = TestClient(main.app)
    fetch = http_fetch(client)
    rows, score = [], defaultdict(lambda: [0, 0])
    with engine.connect() as conn:
        for q in questions(name):
            a = answer(q["q"], fetch, conn, lang=None)
            wrong = check(q, a)
            rows.append((q, a, wrong))
            score[q["lang"]][1] += 1
            score[q["lang"]][0] += not wrong
    return rows, {k: tuple(v) for k, v in score.items()}


def report(name: str, rows, score) -> str:
    out = [f"## Assistant evaluation: {name} set", ""]
    if name in FROZEN:
        sha = file_sha(SETS[name])
        same = (
            "unchanged since it was frozen"
            if sha == FROZEN[name]
            else "CHANGED since it was frozen"
        )
        out += [f"Test questions SHA-256 `{sha[:16]}`: {same}.", ""]
    out += ["| Language | Correct |", "|---|---|"]
    out += [f"| {lang} | {ok} of {n} |" for lang, (ok, n) in score.items()]
    out += ["", "| Lang | Question | Intent | Wards | Result |", "|---|---|---|---|---|"]
    for q, a, wrong in rows:
        result = "correct" if not wrong else "; ".join(wrong)
        out.append(f"| {q['lang']} | {q['q']} | {a.intent} | {', '.join(a.wards)} | {result} |")
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--set", choices=sorted(SETS), default="dev")
    parser.add_argument("--report", type=Path)
    parser.add_argument("--show", action="store_true", help="print every answer")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    rows, score = run(args.set)
    for q, a, wrong in rows:
        if wrong or args.show:
            print(f"[{q['lang']}] {q['q']}\n    {'; '.join(wrong) or 'correct'}")
            if args.show:
                print("    " + a.text.replace("\n", "\n    "))
    for lang, (ok, n) in score.items():
        print(f"{lang}: {ok} of {n} correct")
    text = report(args.set, rows, score)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(text, "utf-8")
        print(f"report: {args.report}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

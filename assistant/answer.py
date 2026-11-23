"""Answers (Stage 17): templates filled from the HazardLens API, or quoted official guidance.

Risk, shelter and alert answers read the live API through `fetch(path, params)`; their words
come only from assistant/templates/{lang}.toml and the Stage 16 alert templates. Advice answers
quote official passages word for word (assistant/retrieve.py) with their source. Nothing is
generated freely: an answer that cannot be built this way says so.

`fetch` returns the JSON body of a GET, or None for a 404. The API gives it its own route
functions (api/main.py); the CLI and evaluation go through the HTTP layer with a TestClient.
"""

import tomllib
from collections.abc import Callable
from datetime import UTC, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

from alerts import engine as alert_engine
from alerts import render
from api.schemas import Alert, AssistantAnswer, GuidanceQuote, Hazard, Severity
from assistant import retrieve
from assistant.understand import Understood, understand

HERE = Path(__file__).resolve().parent
IST = timezone(timedelta(hours=5, minutes=30))
Fetch = Callable[[str, dict], dict | None]
ALL_HAZARDS = (Hazard.FLOOD, Hazard.HEAT, Hazard.LANDSLIDE)


@lru_cache
def templates(lang: str) -> dict:
    with open(HERE / "templates" / f"{lang}.toml", "rb") as f:
        return tomllib.load(f)


def _place(ward_id: str, lang: str) -> str:
    return render.place(ward_id, lang)


def _ist_date(value: str | datetime) -> datetime:
    when = datetime.fromisoformat(value) if isinstance(value, str) else value
    return when.astimezone(IST)


def _date_words(t: dict, day, key: str = "date") -> str:
    return t["days"][key].format(day=day.day, month=t["days"]["months"][day.month - 1])


# --- Risk -----------------------------------------------------------------------------------


def _risk_lines(
    u: Understood, fetch: Fetch, now: datetime
) -> tuple[list[str], list[str], list[str]]:
    t = templates(u.lang)
    lines, notes, runs = [], [], []
    wanted = (now.astimezone(IST) + timedelta(days=1 if u.day == "tomorrow" else 0)).date()
    test = low = stale = False
    for ward in u.wards:
        lines.append(t["risk"]["header"].format(place=_place(ward, u.lang)))
        for hazard in [u.hazard] if u.hazard else ALL_HAZARDS:
            name = t["hazards"][hazard.value]
            body = fetch(f"/v1/wards/{ward}/risk", {"hazard": hazard.value})
            run = (body or {}).get("run")
            risks = (body or {}).get("risks") or []
            if not run or not risks:
                lines.append("- " + t["risk"]["no_run"].format(hazard=name))
                continue
            risk = risks[0]
            if run["run_id"] not in runs:
                runs.append(run["run_id"])
            start, end = _ist_date(risk["valid_from"]), _ist_date(risk["valid_to"])
            covers = start.date() <= wanted <= (end - timedelta(seconds=1)).date()
            if u.day is not None and not covers:  # asked for a day the latest run is not about
                lines.append(
                    "- "
                    + t["risk"]["not_for_day"].format(
                        hazard=name, day=t["days"][u.day], date=_date_words(t, start, "plain")
                    )
                )
            level = Severity(risk["severity"])
            lines.append(
                "- "
                + t["risk"]["line"].format(
                    hazard=name,
                    date=_date_words(t, start),
                    level=t["levels"][level.value],
                    detail=_detail(t, hazard, risk),
                )
            )
            lines.append("  " + _action(t, u.lang, hazard, level))
            test |= bool(run.get("is_test"))
            low |= risk.get("trust") == "low"
            stale |= end < now
    if low:
        notes.append(t["risk"]["low_trust"])
    if stale:
        notes.append(t["risk"]["stale"])
    if test:
        notes.append(t["risk"]["test"])
    if runs:
        notes.append(t["risk"]["footer"].format(runs=", ".join(runs)))
    return lines, notes, runs


def _detail(t: dict, hazard: Hazard, risk: dict) -> str:
    if hazard == Hazard.FLOOD:
        return t["risk"]["detail_flood"].format(pct=round(100 * risk["probability"]))
    if risk.get("value") is None:
        return t["risk"]["detail_none"]
    if hazard == Hazard.HEAT:
        return t["risk"]["detail_heat"].format(value=f"{risk['value']:.1f}")
    return t["risk"]["detail_landslide"].format(value=f"{risk['value']:.0f}")


def _action(t: dict, lang: str, hazard: Hazard, level: Severity) -> str:
    if level in (Severity.GREEN, Severity.YELLOW):
        return t["risk"]["calm"]
    if hazard == Hazard.LANDSLIDE:
        return t["risk"]["landslide_action"]
    code = alert_engine.ACTION[(hazard, level)]
    return render.templates(lang)["actions"][code]["text"]


# --- Shelter and alerts -----------------------------------------------------------------------


def _shelter_lines(u: Understood, fetch: Fetch) -> tuple[list[str], list[str]]:
    t = templates(u.lang)["shelter"]
    lines = []
    hazard = u.hazard or Hazard.FLOOD
    for ward in u.wards:
        place = _place(ward, u.lang)
        body = fetch(f"/v1/wards/{ward}/impact", {"hazard": hazard.value}) or {}
        info = next((w for w in body.get("wards", []) if w.get("ward_id") == ward), {})
        kinds = ["hospital"] if u.hospital else ["shelter", "hospital"]
        for kind in kinds:
            route = info.get(kind)
            if not route:
                lines.append(t["none"].format(place=place))
                break
            km = route.get("distance_m") or route.get("baseline_m") or 0
            values = dict(
                place=place, name=route.get("facility_name") or "?", km=f"{km / 1000:.1f}"
            )
            if route.get("status") == "no_safe_route":
                values["km"] = f"{(route.get('baseline_m') or 0) / 1000:.1f}"
                lines.append(t["no_safe"].format(kind=t[f"kind_{kind}"], **values))
            else:
                lines.append(t[kind].format(**values))
    return lines, [t["note"]]


def _alert_lines(u: Understood, fetch: Fetch) -> tuple[list[str], list[str]]:
    t = templates(u.lang)["alerts"]
    lines, notes = [], []
    for ward in u.wards:
        place = _place(ward, u.lang)
        ours = (fetch("/v1/alerts", {"ward_id": ward}) or {}).get("alerts", [])
        if not ours:
            lines.append(t["ours_none"].format(place=place))
        for body in ours:
            alert = Alert(**body)
            try:
                headline = render.render(alert, u.lang).headline
            except render.UnreviewedLanguage:
                headline = render.render(alert, render.SOURCE).headline
            lines.append(t["ours"].format(headline=headline))
        theirs = fetch("/v1/official-alerts", {"ward_id": ward}) or {}
        official = theirs.get("alerts", [])
        if not official:
            lines.append(t["official_none"].format(place=place))
        for a in official:
            local = (
                a.get("headline_local") if (a.get("language_local") or "")[:2] == u.lang else None
            )
            lines.append(
                t["official"].format(
                    agency=a.get("agency") or a.get("sender") or "?",
                    headline=local or a.get("headline") or a.get("event") or "",
                )
            )
        if theirs.get("last_fetch"):
            notes.append(
                t["official_note"].format(
                    when=_ist_date(theirs["last_fetch"]).strftime("%d %b %Y %H:%M")
                )
            )
    return lines, notes[:1]


# --- Advice ---------------------------------------------------------------------------------


def _advice(u: Understood, conn, k: int) -> tuple[list[str], list[str], list[GuidanceQuote]]:
    t = templates(u.lang)["advice"]
    hazard = u.hazard.value if u.hazard else None
    found, fallback = retrieve.search(conn, u.question, u.lang, hazard, k)
    if not found:
        return [t["none"]], [], []
    lines = ([t["fallback"]] if fallback else []) + [t["intro"]]
    lines += [f"- {p.text}" for p in found]
    quotes = [
        GuidanceQuote(
            id=p.id,
            language=p.lang,
            text=p.text,
            section=p.section,
            page=p.page,
            title=p.title,
            publisher=p.publisher,
            url=p.url,
            score=p.score,
        )
        for p in found
    ]
    notes = []
    for p in found:
        line = t["source"].format(title=p.title, publisher=p.publisher, page=p.page, url=p.url)
        if line not in notes:
            notes.append(line)
    return lines, notes, quotes


# --- The answer -----------------------------------------------------------------------------


def answer(
    question: str,
    fetch: Fetch,
    conn,
    lang: str | None = None,
    now: datetime | None = None,
    k: int = 3,
) -> AssistantAnswer:
    u = understand(question, lang)
    t = templates(u.lang)
    now = now or datetime.now(UTC)
    lines, notes, quotes, runs = [], [], [], []
    if u.intent == "risk":
        lines, notes, runs = _risk_lines(u, fetch, now)
    elif u.intent == "shelter":
        lines, notes = _shelter_lines(u, fetch)
    elif u.intent == "alerts":
        lines, notes = _alert_lines(u, fetch)
    elif u.intent == "advice":
        lines, notes, quotes = _advice(u, conn, k)
    elif u.intent == "clarify":
        lines = [t["other"]["clarify"]]
    else:
        lines = [t["other"]["unknown"]]
    notes.append(t["other"]["prototype"])
    return AssistantAnswer(
        question=question,
        language=u.lang,
        intent=u.intent,
        wards=u.wards,
        places=u.places,
        hazard=u.hazard,
        day=u.day,
        text="\n".join(lines),
        notes=notes,
        quotes=quotes,
        runs=runs,
    )


def main(argv: list[str] | None = None) -> int:
    """python -m assistant.answer "question" [--lang en|hi|mr]: ask through the HTTP API."""
    import argparse
    import sys
    import warnings

    from fastapi.testclient import TestClient

    from api import main as api
    from api.db import engine
    from assistant.eval import http_fetch

    parser = argparse.ArgumentParser(description="Ask the HazardLens assistant.")
    parser.add_argument("question")
    parser.add_argument("--lang", choices=["en", "hi", "mr"])
    args = parser.parse_args(argv)
    warnings.filterwarnings("ignore", message=".*httpx.*")
    sys.stdout.reconfigure(encoding="utf-8")
    with engine.connect() as conn:
        a = answer(args.question, http_fetch(TestClient(api.app)), conn, lang=args.lang)
    print(f"[{a.language} {a.intent} {','.join(a.wards)} {a.hazard or ''} {a.day or ''}]".strip())
    print(a.text)
    for note in a.notes:
        print(f"  {note}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

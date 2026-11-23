"""Alert text in English, Hindi and Marathi from templates (Stage 16).

The signed Alert (Stage 13) carries no words, only an action_code, a level and a ward. This
module turns one message into what a person reads and hears in one language, from the template
files in alerts/templates/ (one per language, plus wards.toml for ward and area names).

Review: a native speaker checks a language and signs it off. The sign-off stores a SHA-256 of
that language's templates in alerts/templates/reviews.json, so any later edit turns it back to
"not reviewed" until someone checks it again. TEST alerts render in every language, marked
"not yet checked"; a live alert renders only in English (the source text) and in languages
whose sign-off still matches.

python -m alerts.render --check                         # missing keys, placeholders, reviews
python -m alerts.render --sheet hi [--out FILE]         # review sheet for a native speaker
python -m alerts.render --sign-off hi --reviewer NAME   # after the review, record it
python -m alerts.render --samples [--out DIR] [--audio] # every kind of message, no database
python -m alerts.render --alert ALERT_ID [--sequence N] [--lang en,hi,mr] [--out DIR] [--audio]
"""

import argparse
import hashlib
import json
import re
import string
import sys
import tomllib
from datetime import UTC, date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

from api.schemas import Alert, AlertText, Hazard, MessageType, Severity, Trust

TEMPLATES = Path(__file__).resolve().parent / "templates"
REVIEWS = TEMPLATES / "reviews.json"
LANGUAGES = ("en", "hi", "mr")
SOURCE = "en"  # the team writes English; the others are translations of it
IST = timezone(timedelta(hours=5, minutes=30))
STOP = {"en": ".", "hi": "।", "mr": "."}  # sentence end, for the spoken headline

COLOUR = {
    Severity.GREEN: "#2e7d32",
    Severity.YELLOW: "#f9a825",
    Severity.ORANGE: "#ef6c00",
    Severity.RED: "#c62828",
}  # as on the map (web/src/App.jsx)
ENDED = "#546e7a"

# What each action shows on the picture card (alerts/card.py draws them).
PICTOGRAMS = {
    "FLOOD_AVOID_LOW_ROADS": ["no_underpass", "ready_bag"],
    "FLOOD_MOVE_UP": ["move_up", "no_wading"],
    "HEAT_LIMIT_SUN": ["avoid_noon", "water"],
    "HEAT_STAY_COOL": ["shade", "water", "doctor"],
    "ALL_CLEAR": ["all_clear"],
}

# Keys a translation may leave out (they fall back to another key).
OPTIONAL = re.compile(r"^(actions\.[A-Z_]+\.spoken|time\.weekdays_spoken)$")


class UnreviewedLanguage(ValueError):
    """A live alert asked for a language no native speaker has signed off."""


# --- Templates ------------------------------------------------------------------------------


@lru_cache
def templates(lang: str) -> dict:
    if lang not in LANGUAGES:
        raise ValueError(f"unknown language {lang!r}; use one of {', '.join(LANGUAGES)}")
    with open(TEMPLATES / f"{lang}.toml", "rb") as f:
        return tomllib.load(f)


@lru_cache
def wards() -> dict:
    with open(TEMPLATES / "wards.toml", "rb") as f:
        return tomllib.load(f)


def language_data(lang: str) -> dict:
    """Everything a reviewer of `lang` signs off: its templates and its ward names."""
    w = wards()
    return {
        "templates": templates(lang),
        "wards": {
            "word": w["word"][lang],
            "letters": w["letters"].get(lang, {}),
            "directions": w["directions"][lang],
            "areas": {ward: names[lang] for ward, names in w["areas"].items()},
        },
    }


def sha256(lang: str) -> str:
    blob = json.dumps(language_data(lang), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def leaves(tree: dict, prefix: str = "") -> dict[str, object]:
    out = {}
    for key, value in tree.items():
        name = f"{prefix}{key}"
        if isinstance(value, dict):
            out |= leaves(value, name + ".")
        else:
            out[name] = value
    return out


def placeholders(text: str) -> set[str]:
    return {f for _, f, _, _ in string.Formatter().parse(text) if f}


def problems(lang: str) -> list[str]:
    """Keys missing against English, extra keys, and placeholders that differ."""
    source, mine = leaves(templates(SOURCE)), leaves(templates(lang))
    out = [f"missing {k}" for k in sorted(source.keys() - mine.keys()) if not OPTIONAL.match(k)]
    out += [
        f"not in English: {k}" for k in sorted(mine.keys() - source.keys()) if not OPTIONAL.match(k)
    ]
    for key in sorted(source.keys() & mine.keys()):
        a, b = source[key], mine[key]
        if isinstance(a, list):
            if not isinstance(b, list) or len(a) != len(b):
                out.append(f"{key}: needs {len(a)} items")
        elif isinstance(a, str) and placeholders(a) != placeholders(str(b)):
            out.append(
                f"{key}: placeholders {sorted(placeholders(str(b)))}, not {sorted(placeholders(a))}"
            )
    areas = wards()["areas"]
    out += [f"ward {w}: no {lang} area name" for w, names in areas.items() if not names.get(lang)]
    return out


# --- Reviews --------------------------------------------------------------------------------


def reviews() -> dict:
    return json.loads(REVIEWS.read_text("utf-8")) if REVIEWS.exists() else {}


def review_status(lang: str) -> tuple[bool, str]:
    record = reviews().get(lang)
    if record is None:
        return False, "not reviewed"
    who = f"{record['reviewer']} on {record['date']}"
    if record["sha256"] != sha256(lang):
        return False, f"changed since {who} reviewed it"
    return True, f"reviewed by {who}"


def is_reviewed(lang: str) -> bool:
    return review_status(lang)[0]


def sign_off(lang: str, reviewer: str, when: date | None = None) -> dict:
    found = problems(lang)
    if found:
        raise ValueError(f"{lang} templates have problems: {'; '.join(found)}")
    if not reviewer.strip():
        raise ValueError("a reviewer name is needed")
    record = {
        "reviewer": reviewer.strip(),
        "date": (when or datetime.now(IST).date()).isoformat(),
        "sha256": sha256(lang),
    }
    everything = reviews() | {lang: record}
    REVIEWS.write_text(
        json.dumps(everything, indent=2, ensure_ascii=False, sort_keys=True) + "\n", "utf-8"
    )
    return record


# --- Pieces ---------------------------------------------------------------------------------


def place(ward_id: str, lang: str, spoken: bool = False) -> str:
    """'K/West (Andheri West)' or, spoken, 'kay West, Andheri West'; in Hindi and Marathi the
    letter in Devanagari and the word for ward after it."""
    w = wards()
    letter, _, direction = ward_id.partition("-")
    if lang == SOURCE and not spoken:
        name = letter
    else:
        name = w["letters"][lang][letter]
    if direction:
        name += (" " if spoken else "/") + w["directions"][lang][direction]
    name += w["word"][lang]
    area = w["areas"][ward_id][lang]
    return f"{name}, {area}" if spoken else f"{name} ({area})"


def _moment(when: datetime) -> tuple[date, str, str]:
    """The IST day, part of day and HH:MM an expiry falls in. Midnight belongs to the day
    before it, and so does the small hours' night."""
    local = when.astimezone(IST)
    if local.hour == 0 and local.minute == 0:
        return local.date() - timedelta(days=1), "midnight", "00:00"
    if local.hour < 5:
        return local.date() - timedelta(days=1), "night", f"{local:%H:%M}"
    part = "morning" if local.hour < 12 else "afternoon" if local.hour < 16 else "evening"
    if local.hour >= 20:
        part = "night"
    return local.date(), part, f"{local:%H:%M}"


def until_text(t: dict, expires: datetime) -> str:
    day, part, hhmm = _moment(expires)
    clock = t["time"]["midnight"] if part == "midnight" else hhmm
    on = t["time"]["date"].format(
        weekday=t["time"]["weekdays"][day.weekday()],
        day=day.day,
        month=t["time"]["months"][day.month - 1],
    )
    return t["text"]["until"].format(time=clock, date=on)


def until_spoken(t: dict, expires: datetime, issued: datetime) -> str:
    day, part, _ = _moment(expires)
    ahead = (day - issued.astimezone(IST).date()).days
    if ahead <= 0:
        word = t["time"]["today"]
    elif ahead == 1:
        word = t["time"]["tomorrow"]
    else:
        names = t["time"].get("weekdays_spoken") or t["time"]["weekdays"]
        word = t["time"]["on_weekday"].format(weekday=names[day.weekday()])
    when = t["time"]["spoken"].format(part=t["time"]["parts"][part], day=word)
    return t["text"]["until_spoken"].format(when=when)


def _sentence(text: str, lang: str) -> str:
    text = text.strip()
    return text if text.endswith((".", "।", "!", "?")) else text + STOP[lang]


# --- Rendering ------------------------------------------------------------------------------


def render(alert: Alert, lang: str) -> AlertText:
    """One message in one language. A live alert in a language that is not signed off raises
    UnreviewedLanguage; English, the source text, always renders."""
    t = templates(lang)
    reviewed = is_reviewed(lang)
    if not alert.is_test and not reviewed and lang != SOURCE:
        raise UnreviewedLanguage(f"{lang}: {review_status(lang)[1]}; live alerts need a review")
    if alert.hazard.value not in t["events"]:
        raise ValueError(f"no templates for {alert.hazard.value} alerts")
    action = t["actions"].get(alert.action_code)
    if action is None:
        raise ValueError(f"no {lang} template for action {alert.action_code}")

    cancel = alert.message_type == MessageType.CANCEL
    level = t["levels"]["ended" if cancel else alert.severity.value]
    pattern = t["headline"][f"{alert.message_type.value}_{alert.hazard.value}"]
    headline = pattern.format(level=level, place=place(alert.ward_id, lang))

    notes, speech = [], []
    if alert.is_test:
        notes.append(t["text"]["test"])
        speech.append(t["text"]["test_spoken"])
    speech.append(
        _sentence(pattern.format(level=level, place=place(alert.ward_id, lang, True)), lang)
    )
    if not cancel:
        speech.append(until_spoken(t, alert.expires_at, alert.issued_at))
    speech.append(action.get("spoken", action["text"]))
    if alert.trust == Trust.LOW and not cancel:
        notes.append(t["text"]["low_trust"])
        speech.append(t["text"]["low_trust"])
    if not reviewed and lang != SOURCE:
        notes.append(t["text"]["unreviewed"])
    speech += [t["text"]["official_spoken"], t["text"]["emergency_spoken"]]

    pictograms = PICTOGRAMS.get(alert.action_code, [])
    return AlertText(
        alert_id=alert.alert_id,
        sequence=alert.sequence,
        language=lang,
        cap_language=t["language"]["cap"],
        level_label=level,
        colour=ENDED if cancel else COLOUR[alert.severity],
        event=t["events"][alert.hazard.value],
        place=place(alert.ward_id, lang),
        headline=headline,
        until=None if cancel else until_text(t, alert.expires_at),
        instruction=action["text"],
        notes=notes,
        footer=[t["text"]["emergency"], t["text"]["official"]],
        pictograms=pictograms,
        captions=[t["pictograms"][p] for p in pictograms],
        speech=" ".join(speech),
        reviewed=reviewed,
        template_sha256=sha256(lang),
    )


def render_all(alert: Alert, languages=LANGUAGES) -> tuple[dict[str, AlertText], list[str]]:
    """Every language the alert may go out in, and why any was left out."""
    out, skipped = {}, []
    for lang in languages:
        try:
            out[lang] = render(alert, lang)
        except UnreviewedLanguage as exc:
            skipped.append(str(exc))
    return out, skipped


def voice_model(lang: str) -> str:
    return templates(lang)["language"]["voice"]


# --- Samples and review sheets --------------------------------------------------------------


def samples(ward_id: str = "K-W") -> list[Alert]:
    """One message of every kind the engine sends, for review sheets and tests."""
    issued = datetime(2025, 8, 18, 18, 0, tzinfo=IST).astimezone(UTC)
    onset = datetime(2025, 8, 19, 0, 0, tzinfo=IST).astimezone(UTC)
    end = onset + timedelta(days=1)
    base = dict(key_id="sample", ward_id=ward_id, issued_at=issued, expires_at=end, onset=onset)
    out = []
    for hazard, severity, code, trust in (
        (Hazard.FLOOD, Severity.ORANGE, "FLOOD_AVOID_LOW_ROADS", Trust.HIGH),
        (Hazard.FLOOD, Severity.RED, "FLOOD_MOVE_UP", Trust.LOW),
        (Hazard.HEAT, Severity.ORANGE, "HEAT_LIMIT_SUN", Trust.MEDIUM),
        (Hazard.HEAT, Severity.RED, "HEAT_STAY_COOL", Trust.MEDIUM),
    ):
        alert_id = f"sample-{hazard.value}-{severity.value}"
        out.append(
            Alert(
                alert_id=alert_id,
                sequence=1,
                hazard=hazard,
                severity=severity,
                action_code=code,
                trust=trust,
                **base,
            )
        )
    out.append(
        out[0].model_copy(
            update={
                "sequence": 2,
                "message_type": MessageType.UPDATE,
                "severity": Severity.RED,
                "action_code": "FLOOD_MOVE_UP",
            }
        )
    )
    out.append(
        out[0].model_copy(
            update={
                "sequence": 3,
                "message_type": MessageType.CANCEL,
                "action_code": "ALL_CLEAR",
                "expires_at": issued + timedelta(hours=6),
            }
        )
    )
    return out


def review_sheet(lang: str) -> str:
    """Markdown for a native speaker: every template beside the English, then whole messages."""
    if lang == SOURCE:
        raise ValueError("English is the source text; review sheets are for hi and mr")
    t_en, t = leaves(templates(SOURCE)), leaves(templates(lang))
    status = review_status(lang)[1]
    rows = [
        f"# Review sheet: {templates(lang)['language']['name']} ({lang})",
        "",
        f"Templates `alerts/templates/{lang}.toml` and `wards.toml`, "
        f"SHA-256 `{sha256(lang)[:16]}`. "
        f"Status: {status}.",
        "",
        "Please check each line: is the meaning the same as the English, is it plain and calm, "
        "would someone in Mumbai say it this way, are the ward and area names right? Write your "
        "changes in the last column. Words in {braces} are filled in automatically; keep them. "
        "Spoken lines are read aloud by a computer voice, so numbers are written as words.",
        "",
        "Please also listen to the voice: `python -m alerts.render --samples --audio` writes "
        "every message below as a WAV file in `data/alerts/samples/`. Note any word that is "
        "hard to make out, above all the alert level; it can be said differently from how it "
        "is written.",
        "",
        "| Key | English | Current | Change to |",
        "|---|---|---|---|",
    ]
    for key in sorted(t_en.keys() | t.keys()):
        if key.startswith("language."):
            continue
        en, mine = t_en.get(key, ""), t.get(key, "")
        if isinstance(en, list):
            en, mine = ", ".join(en), ", ".join(mine) if isinstance(mine, list) else mine
        rows.append(f"| `{key}` | {_cell(en)} | {_cell(mine)} | |")
    rows += [
        "",
        "## Ward and area names",
        "",
        "| Ward | English | Current | Change to |",
        "|---|---|---|---|",
    ]
    for ward in wards()["areas"]:
        rows.append(f"| {ward} | {place(ward, SOURCE)} | {place(ward, lang)} | |")
    rows += ["", "## Whole messages", ""]
    for alert in samples():
        en, mine = render(alert, SOURCE), render(alert, lang)
        rows += [
            f"### {alert.message_type.value} · {alert.hazard.value} · {alert.severity.value} · "
            f"trust {alert.trust.value}",
            "",
            f"- **Headline:** {mine.headline}  \n  _{en.headline}_",
        ]
        if mine.until:
            rows.append(f"- **Until:** {mine.until}  \n  _{en.until}_")
        rows += [
            f"- **Instruction:** {mine.instruction}  \n  _{en.instruction}_",
            f"- **Spoken:** {mine.speech}",
            f"- **Card:** {' · '.join(mine.captions)}",
            "",
        ]
    rows += [
        "## Sign-off",
        "",
        "Once the changes are in the template file, the reviewer's name is recorded with",
        f'`python -m alerts.render --sign-off {lang} --reviewer "NAME"`.',
        "",
    ]
    return "\n".join(rows)


def _cell(value: object) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


# --- Files ----------------------------------------------------------------------------------


def write_files(alert: Alert, out: Path, languages=LANGUAGES, audio: bool = False) -> list[Path]:
    """Text (JSON), picture card (SVG) and, with `audio`, speech (WAV) per language."""
    from alerts import card

    out.mkdir(parents=True, exist_ok=True)
    written = []
    texts, skipped = render_all(alert, languages)
    for message in skipped:
        print(f"  skipped {message}")
    for lang, text in texts.items():
        stem = out / f"{alert.alert_id}-{alert.sequence}-{lang}"
        stem.with_suffix(".json").write_text(
            json.dumps(text.model_dump(mode="json"), indent=2, ensure_ascii=False), "utf-8"
        )
        stem.with_suffix(".svg").write_text(card.svg(alert, text), "utf-8")
        written += [stem.with_suffix(".json"), stem.with_suffix(".svg")]
        if audio:
            from alerts import voice

            wav = voice.speak(text.speech, lang, voice_model(lang))
            target = stem.with_suffix(".wav")
            target.write_bytes(wav.read_bytes())
            written.append(target)
    return written


# --- CLI ------------------------------------------------------------------------------------


def check() -> int:
    bad = 0
    for lang in LANGUAGES:
        found = problems(lang) if lang != SOURCE else []
        ok, status = review_status(lang)
        print(f"{lang}  {templates(lang)['language']['name']:8} {sha256(lang)[:12]}  {status}")
        for p in found:
            print(f"    {p}")
        bad += len(found)
        for alert in samples():
            render(alert, lang)  # every kind of message renders
    return 1 if bad else 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--check", action="store_true")
    p.add_argument("--sheet", metavar="LANG")
    p.add_argument("--sign-off", metavar="LANG")
    p.add_argument("--reviewer")
    p.add_argument("--samples", action="store_true")
    p.add_argument("--alert", metavar="ALERT_ID")
    p.add_argument("--sequence", type=int)
    p.add_argument("--lang", default=",".join(LANGUAGES))
    p.add_argument("--out", type=Path)
    p.add_argument("--audio", action="store_true", help="also speak each message (MMS-TTS)")
    args = p.parse_args(argv)
    languages = [x.strip() for x in args.lang.split(",") if x.strip()]

    if args.check:
        return check()
    if args.sheet:
        sheet = review_sheet(args.sheet)
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(sheet, "utf-8")
            print(f"review sheet: {args.out}")
        else:
            sys.stdout.reconfigure(encoding="utf-8")
            print(sheet)
        return 0
    if args.sign_off:
        record = sign_off(args.sign_off, args.reviewer or "")
        print(f"{args.sign_off}: signed off by {record['reviewer']} on {record['date']}")
        return 0
    if args.samples:
        out = args.out or Path("data/alerts/samples")
        for alert in samples():
            write_files(alert, out, languages, args.audio)
        print(f"samples: {out}")
        return 0
    if args.alert:
        from alerts import engine
        from api.db import SessionLocal

        with SessionLocal() as session:
            history = engine.messages(session, args.alert)
        chosen = [m for m in history if args.sequence in (None, m.sequence)]
        if not chosen:
            print(f"no issued message {args.alert} {args.sequence or ''}".strip())
            return 1
        out = args.out or Path("data/alerts/rendered")
        for path in write_files(chosen[-1], out, languages, args.audio):
            print(f"  {path}")
        return 0
    p.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())

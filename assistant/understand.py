"""What a question asks (Stage 17): language, place, hazard, day and intent, by fixed rules.

No language model reads the question. Places come from the ward names in
alerts/templates/wards.toml and the localities in assistant/places.toml; hazards, days and
intents from word lists in English, Hindi and Marathi below. Marathi joins case endings to
names (कुर्ल्यात, दादरमध्ये, वरळीसाठी), so a Devanagari name also matches when followed by one of
those endings, including the oblique form of names ending in -ा or -े (कुर्ला: कुर्ल्यात).

Intents: risk (level for a place), shelter (nearest shelter or hospital), alerts (alerts in
force), advice (official guidance), clarify (a risk question without a place), unknown.
"""

import re
import tomllib
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from alerts import render
from api.schemas import Hazard

HERE = Path(__file__).resolve().parent
DEVANAGARI = re.compile(r"[ऀ-ॿ]")

# Case endings and postpositions that may follow a Devanagari place name inside one word.
ENDINGS = (
    "",
    "त",
    "ात",
    "ला",
    "ना",
    "मध्ये",
    "मधे",
    "मधील",
    "तील",
    "ची",
    "चा",
    "चे",
    "च्या",
    "साठी",
    "ने",
    "हून",
    "तून",
    "ातून",
    "पासून",
    "जवळ",
    "वर",
    "कडे",
    "स",
    "ाला",
    "मे",
    "में",
    "ही",
)

DIRECTIONS = {
    "n": "N",
    "north": "N",
    "s": "S",
    "south": "S",
    "e": "E",
    "east": "E",
    "w": "W",
    "west": "W",
    "c": "C",
    "central": "C",
    "उत्तर": "N",
    "दक्षिण": "S",
    "पूर्व": "E",
    "पश्चिम": "W",
    "मध्य": "C",
}
WARD_WORDS = {"वार्ड", "विभाग"}

# Hazard words. Latin: whole-word regexes. Devanagari: word prefixes, minus look-alikes.
LATIN_HAZARD = {
    Hazard.FLOOD: r"\b(flood\w*|waterlog\w*|water[- ]?logging|inundat\w*|rain\w*|water enter\w*)\b",
    Hazard.HEAT: r"\b(heat\w*|hot|hotter|temperature\w*|sunstroke|heatstroke|humid\w*|cool\w*)\b",
    Hazard.LANDSLIDE: r"\b(landslide\w*|landslip\w*|mudslide\w*|rockfall\w*)\b",
}
DEV_HAZARD = {
    Hazard.FLOOD: ("बाढ़", "बाढ", "जलभराव", "बारिश", "पूर", "पुरा", "पुराच", "पाऊस", "पावसा"),
    Hazard.HEAT: (
        "गर्मी",
        "गरमी",
        "तापमान",
        "उष्ण",
        "उष्मा",
        "उन्हाळ",
        "उन्हात",
        "उकाडा",
        "सनस्ट्रोक",
        "ठंडा",
        "ठंडे",
        "थंड",
    ),
    Hazard.LANDSLIDE: ("भूस्खलन", "दरड"),
}
DEV_HAZARD_EXACT = {Hazard.HEAT: ("लू", "ऊन")}
DEV_HAZARD_PHRASES = {Hazard.FLOOD: ("पानी भर", "पाणी साच", "पानी जम")}
NOT_HAZARD = ("पूर्व", "पूर्ण", "पुरे", "पुरेसे", "पुरवठा", "पूरक", "उष्णकटिबंध")

LATIN_DAY = {"today": r"\b(today|tonight|now)\b", "tomorrow": r"\btomorrow\b"}
DEV_DAY = {"today": ("आज", "अभी", "आत्ता", "आता"), "tomorrow": ("कल", "उद्या")}

CUES = {
    "shelter": (
        r"\b(shelter\w*|hospital\w*|evacuat\w*|refuge|relief camp\w*)\b",
        ("आश्रय", "अस्पताल", "हॉस्पिटल", "निवारा", "रुग्णालय", "दवाखान"),
    ),
    "hospital": (r"\bhospital\w*\b", ("अस्पताल", "हॉस्पिटल", "रुग्णालय", "दवाखान")),
    "alerts": (
        r"\b(alert\w*|warning\w*|advisor(y|ies)|issued|official\w*)\b",
        ("अलर्ट", "चेतावनी", "इशारा", "चेतावण", "जारी"),
    ),
    "advice": (
        r"\b(what should|what (do|can) i|what to|how (do|can|to|should)|should i|tips?|advice|"
        r"safe to|signs? of|warning signs|what are the|first aid|emergency kit|kit|prepare\w*|"
        r"keep .* cool|protect)\b",
        (
            "क्या करें",
            "क्या करना",
            "कैसे",
            "क्या रखें",
            "क्या न करें",
            "तैयारी",
            "किट",
            "काय करावे",
            "कसे",
            "काय ठेवावे",
            "काय करू",
            "प्राथमिक चिकित्सा",
            "प्रथमोपचार",
        ),
    ),
    "forecast": (
        r"\b(will|going to|forecast\w*|expected|risk\w*|danger\w*|safe|how hot|chance)\b",
        (
            "होगा",
            "होगी",
            "होंगे",
            "आएगी",
            "आएगा",
            "चलेगी",
            "भरेगा",
            "येईल",
            "असेल",
            "साचेल",
            "होईल",
            "खतरा",
            "धोका",
            "स्थिति",
            "परिस्थिती",
            "आशंका",
            "शक्यता",
        ),
    ),
}
# Marathi verbs of advice (करावे, ठेवावे, प्यावे, घालावे, वाचावे) and Hindi requests (पहनें).
ADVICE_VERB = re.compile(r"[ऀ-ॿ]+ावे\b|[ऀ-ॿ]+ावी\b|पहनें|पिएं|पीएं|बचें")

MARATHI = {
    "आहे",
    "आहेत",
    "काय",
    "कसे",
    "कशी",
    "कसा",
    "कुठे",
    "उद्या",
    "येईल",
    "असेल",
    "करावे",
    "नका",
    "आणि",
    "किती",
    "कोणते",
    "कोणता",
    "कोणती",
    "होईल",
    "झाल्यास",
    "येथे",
    "जवळ",
    "मला",
    "काही",
    "दिला",
    "जवळचे",
    "धोका",
    "साचेल",
    "कोण",
    "जिंकला",
    "पाणी",
    "करा",
    "द्यावे",
    "आता",
    "आत्ता",
}
HINDI = {
    "है",
    "हैं",
    "क्या",
    "कैसे",
    "कहाँ",
    "कहां",
    "में",
    "कल",
    "होगा",
    "होगी",
    "करें",
    "लिए",
    "और",
    "कितनी",
    "कितना",
    "कौन",
    "से",
    "पर",
    "जाए",
    "की",
    "के",
    "कोई",
    "हुई",
    "हुआ",
    "मुझे",
    "खतरा",
    "सा",
    "पास",
    "पानी",
    "करना",
    "चाहिए",
    "सकते",
    "गया",
    "रहा",
    "अभी",
}
# Marathi word endings Hindi does not use this way.
MARATHI_ENDINGS = ("मध्ये", "्यात", "साठी", "ावे", "ावी", "ाचे", "ाची", "ाचा", "ाच्या", "ल्या")


@dataclass
class Understood:
    question: str
    lang: str
    intent: str
    wards: list[str] = field(default_factory=list)
    places: list[str] = field(default_factory=list)  # the names that matched
    hazard: Hazard | None = None
    day: str | None = None
    hospital: bool = False  # a shelter question that asks for a hospital


def normalise(text: str) -> str:
    text = unicodedata.normalize("NFC", text).lower()
    text = text.replace("ँ", "ं").replace("‍", "").replace("‌", "")
    return re.sub(r"[^\wऀ-ॿ/]+", " ", text).replace("_", " ").strip()


def tokens(text: str) -> list[str]:
    return normalise(text).replace("/", " / ").split()


def detect_language(question: str, hint: str | None = None) -> str:
    if not DEVANAGARI.search(question):
        return "en"
    words = set(tokens(question))
    marathi = len(words & MARATHI) + sum(w.endswith(MARATHI_ENDINGS) for w in words)
    marathi += 2 * ("ळ" in question)  # the letter is common in Marathi and rare in Hindi
    hindi = len(words & HINDI)
    if marathi > hindi:
        return "mr"
    if hindi > marathi:
        return "hi"
    return hint if hint in ("hi", "mr") else "hi"


# --- Places ---------------------------------------------------------------------------------


@lru_cache
def gazetteer() -> list[tuple[list[str], tuple[str, ...]]]:
    """(name as tokens, wards), longest names first."""
    names: dict[str, set[str]] = {}
    for ward, areas in render.wards()["areas"].items():
        for name in areas.values():
            names.setdefault(normalise(name), set()).add(ward)
    with open(HERE / "places.toml", "rb") as f:
        for place in tomllib.load(f)["place"]:
            for name in place["names"]:
                names.setdefault(normalise(name), set()).update(place["wards"])
    out = [(name.split(), tuple(sorted(wards))) for name, wards in names.items()]
    return sorted(out, key=lambda item: -sum(len(t) for t in item[0]))


def _oblique(word: str) -> list[str]:
    """Marathi oblique stems: कुर्ला -> कुर्ल्या, वांद्रे -> वांद्र्या."""
    if word.endswith(("ा", "े")):
        return [word[:-1] + "्या"]
    return []


def _word_matches(name_word: str, word: str) -> bool:
    if word == name_word:
        return True
    if not DEVANAGARI.search(name_word):
        return word in (name_word + "s", name_word + "'s")
    for stem in [name_word, *_oblique(name_word)]:
        if word.startswith(stem) and word[len(stem) :] in ENDINGS:
            return True
    return False


def find_places(words: list[str]) -> tuple[list[str], list[str]]:
    """Wards and matched names. Longer names win: 'andheri west' is K/W only."""
    taken = [False] * len(words)
    wards, names = [], []
    for name, name_wards in gazetteer():
        n = len(name)
        for i in range(len(words) - n + 1):
            if any(taken[i : i + n]):
                continue
            head_ok = all(words[i + k] == name[k] for k in range(n - 1))
            if head_ok and _word_matches(name[-1], words[i + n - 1]):
                for k in range(i, i + n):
                    taken[k] = True
                names.append(" ".join(words[i : i + n]))
                wards += [w for w in name_wards if w not in wards]
    return wards, names


def find_ward_ids(text: str) -> list[str]:
    """Ward ids written out: 'ward K/E', 'K-West', 'ward A', 'के/पश्चिम वार्ड'."""
    known = set(render.wards()["areas"])
    out = []
    latin = normalise(text)
    for m in re.finditer(
        r"\b(?:ward\s+)?([a-t])\s*(?:/|-|\s)\s*(north|south|east|west|central|[nsewc])\b"
        r"(?=\s*(?:ward|$|\?|[^a-z]))",
        latin,
    ):
        before = latin[max(0, m.start() - 6) : m.start()]
        explicit = "/" in m.group(0) or "-" in m.group(0) or "ward" in m.group(0) + before
        ward = f"{m.group(1).upper()}-{DIRECTIONS[m.group(2)]}"
        if explicit and ward in known and ward not in out:
            out.append(ward)
    for m in re.finditer(r"\bward\s+([a-t])\b(?!\s*(?:/|-))", latin):
        ward = m.group(1).upper()
        if ward in known and ward not in out:
            out.append(ward)
    # Devanagari: a letter name, then "/direction" or "direction वार्ड" or "वार्ड".
    letters = {v: k for k, v in render.wards()["letters"]["hi"].items()}
    words = tokens(text)
    for i, word in enumerate(words):
        if word not in letters:
            continue
        rest = words[i + 1 : i + 4]
        ward = None
        if len(rest) >= 2 and rest[0] == "/" and rest[1] in DIRECTIONS:
            ward = f"{letters[word]}-{DIRECTIONS[rest[1]]}"
        elif len(rest) >= 2 and rest[0] in DIRECTIONS and rest[1] in WARD_WORDS:
            ward = f"{letters[word]}-{DIRECTIONS[rest[0]]}"
        elif rest and rest[0] in WARD_WORDS:
            ward = letters[word]
        if ward and ward in known and ward not in out:
            out.append(ward)
    return out


# --- Hazard, day, cues ----------------------------------------------------------------------


def _dev_words(text: str) -> list[str]:
    return [w for w in tokens(text) if DEVANAGARI.search(w)]


def find_hazard(text: str) -> Hazard | None:
    latin = normalise(text)
    words = _dev_words(text)
    found = []
    for hazard in (Hazard.LANDSLIDE, Hazard.HEAT, Hazard.FLOOD):
        hit = re.search(LATIN_HAZARD[hazard], latin) is not None
        hit |= any(w.startswith(DEV_HAZARD[hazard]) and not w.startswith(NOT_HAZARD) for w in words)
        hit |= any(w in DEV_HAZARD_EXACT.get(hazard, ()) for w in words)
        hit |= any(p in latin for p in DEV_HAZARD_PHRASES.get(hazard, ()))
        if hit:
            found.append(hazard)
    if Hazard.HEAT in found and re.search(r"\bheat\w*\b", latin) is None and len(found) > 1:
        found.remove(Hazard.HEAT)  # "rain ... temperature" style mixes: the other hazard leads
    return found[0] if found else None


def find_day(text: str) -> str | None:
    latin = normalise(text)
    words = set(tokens(text))
    for day in ("tomorrow", "today"):
        if re.search(LATIN_DAY[day], latin) or words & set(DEV_DAY[day]):
            return day
    return None


# When, relative to the event, a question asks about: matched against guidance section names.
PHASES = {
    "before": (
        r"\b(before|prepar\w*|ready|in advance)\b",
        ("पहले", "तैयारी", "पूर्वी", "पुर्वी", "तयारी", "आधी"),
    ),
    "during": (r"\b(during|while)\b", ("दौरान", "के समय", "दरम्यान", "आल्यावर")),
    "after": (r"\b(after|afterwards|once the water)\b", ("बाद", "नंतर")),
}


def find_phase(text: str) -> str | None:
    latin = normalise(text)
    for phase, (pattern, words) in PHASES.items():
        if re.search(pattern, latin) or any(w in latin for w in words):
            return phase
    return None


def has_cue(text: str, cue: str) -> bool:
    latin = normalise(text)
    pattern, words = CUES[cue]
    if re.search(pattern, latin):
        return True
    if any(w in latin for w in words):
        return True
    return cue == "advice" and ADVICE_VERB.search(unicodedata.normalize("NFC", text)) is not None


# --- Intent ---------------------------------------------------------------------------------


def understand(question: str, lang: str | None = None) -> Understood:
    language = detect_language(question, lang) if lang in (None, "", "auto") else lang
    if lang in ("hi", "mr") and not DEVANAGARI.search(question):
        language = "en"  # typed in English while the page is in Hindi or Marathi
    words = tokens(question)
    wards = find_ward_ids(question)
    place_wards, places = find_places(words)
    wards += [w for w in place_wards if w not in wards]
    hazard, day = find_hazard(question), find_day(question)
    out = Understood(question, language, "unknown", wards, places, hazard, day)

    if wards:
        if has_cue(question, "shelter"):
            out.intent, out.hospital = "shelter", has_cue(question, "hospital")
        elif has_cue(question, "alerts") and hazard is None:
            out.intent = "alerts"
        else:
            out.intent = "risk"
    elif has_cue(question, "advice"):
        out.intent = "advice"
    elif hazard is not None and (day is not None or has_cue(question, "forecast")):
        out.intent = "clarify"
    elif hazard is not None:
        out.intent = "advice"
    elif has_cue(question, "shelter") or has_cue(question, "alerts"):
        out.intent = "clarify"
    return out

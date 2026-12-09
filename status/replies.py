"""Reading a texted reply after an alert (Stage 40): safe, help, or not understood.

Replies come in English, Hindi and Marathi, in Devanagari or typed in Latin letters, often with
typos. The rules, in order:
- any help word (help, sos, madad, मदद, मदत, बचाओ, वाचवा...) means help;
- a safe word with a "not" (not, nahi, नहीं, नाही) means help too: "not safe" is a call for help;
- a safe word (safe, ok, surakshit, सुरक्षित, सुखरूप, ठीक...) means safe;
- anything else is not understood, and the person is asked again.
A Latin word of 4 letters or more counts if it is one typo (a letter changed, added, dropped or
two swapped) away from safe, help or madad. When in doubt between safe and help, help wins: a
missed call for help costs more than an extra check.
"""

import re
import unicodedata

HELP = {
    "help",
    "helpme",
    "sos",
    "madad",
    "madat",
    "bachao",
    "bachaao",
    "bachav",
    "vachva",
    "मदद",
    "मदत",
    "बचाओ",
    "बचाव",
    "वाचवा",
    "सहायता",
    "मदतीची",
}
SAFE = {
    "safe",
    "ok",
    "okay",
    "fine",
    "surakshit",
    "suraksit",
    "sukhrup",
    "theek",
    "thik",
    "सुरक्षित",
    "सुरक्षीत",
    "सुखरूप",
    "सुखरुप",
    "ठीक",
}
NOT = {"not", "nahi", "nahin", "nahee", "nai", "नहीं", "नही", "नाही"}  # not "no": "no problem"
FUZZY = {"safe": "safe", "help": "help", "madad": "help"}  # Latin targets for one-typo matches


def _one_typo(a: str, b: str) -> bool:
    """Damerau distance at most 1 (one substitution, insertion, deletion or swap)."""
    if a == b:
        return True
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        diff = [i for i in range(len(a)) if a[i] != b[i]]
        if len(diff) == 1:
            return True
        return (
            len(diff) == 2
            and diff[1] == diff[0] + 1
            and a[diff[0]] == b[diff[1]]
            and a[diff[1]] == b[diff[0]]
        )
    short, long_ = (a, b) if len(a) < len(b) else (b, a)
    return any(long_[:i] + long_[i + 1 :] == short for i in range(len(long_)))


def words(text: str) -> list[str]:
    text = unicodedata.normalize("NFC", text).lower()
    # Devanagari letters and vowel signs stay; punctuation and the danda become spaces.
    return re.findall(r"[a-z]+|[ऀ-ॣ०-ॿ]+", text)


def parse(text: str) -> str | None:
    """'safe', 'help' or None (not understood)."""
    ws = words(text)
    joined = "".join(w for w in ws if w.isascii())
    found = set()
    for w in ws:
        if w in HELP:
            found.add("help")
        elif w in SAFE:
            found.add("safe")
        elif w.isascii() and len(w) >= 4:
            for target, meaning in FUZZY.items():
                if _one_typo(w, target):
                    found.add(meaning)
    if not found and joined in ("helpme", "imsafe", "iamsafe"):
        found.add("help" if joined == "helpme" else "safe")
    if "help" in found:
        return "help"
    if "safe" in found:
        return "help" if any(w in NOT for w in ws) else "safe"
    return None


# What the gateway texts back (counted against the daily SMS cap like everything it sends).
ASK = {
    "en": "HazardLens: reply SAFE if you are safe, or HELP if you need help.",
    "hi": "HazardLens: सुरक्षित हैं तो SAFE, मदद चाहिए तो HELP लिखकर भेजें।",
    "mr": "HazardLens: सुरक्षित असाल तर SAFE, मदत हवी असेल तर HELP असे उत्तर पाठवा.",
}
GOT_SAFE = {
    "en": "HazardLens: thank you, you are marked safe.",
    "hi": "HazardLens: धन्यवाद, आपको सुरक्षित दर्ज किया गया है।",
    "mr": "HazardLens: धन्यवाद, तुमची नोंद सुरक्षित अशी झाली आहे.",
}
GOT_HELP = {
    "en": "HazardLens: your call for help is recorded for the operators. In danger now, call 112.",
    "hi": "HazardLens: मदद का आपका अनुरोध दर्ज हो गया है। तुरंत खतरा हो तो 112 पर कॉल करें।",
    "mr": "HazardLens: तुमची मदतीची विनंती नोंदवली आहे. लगेच धोका असल्यास 112 वर कॉल करा.",
}


def reply_for(verdict: str | None, language: str, is_test: bool = True) -> str:
    table = {"safe": GOT_SAFE, "help": GOT_HELP}.get(verdict or "", ASK)
    return ("TEST " if is_test else "") + table.get(language, table["en"])

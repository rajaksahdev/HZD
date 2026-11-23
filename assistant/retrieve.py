"""Search official guidance (Stage 17): passages in pgvector, multilingual embeddings.

The passages are assistant/guidance/{en,hi,mr}.toml, each naming a source in sources.toml.
Embeddings come from intfloat/multilingual-e5-small (MIT licence, 118M parameters, CPU,
downloaded once into data/hf/), which places a Hindi or Marathi question near passages with
the same meaning in any of the three languages. Vectors live in the guidance_passages table
(pgvector), rebuilt for passages whose text changed.

Search keeps to the question's language and hazard; when the guidance has nothing for that
hazard in that language (landslides in Hindi and Marathi), it searches the English passages.

python -m assistant.retrieve --build
python -m assistant.retrieve --search "लू लगने पर क्या करें" --lang hi [--hazard heat]
"""

import argparse
import hashlib
import sys
import tomllib
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np
from sqlalchemy import text

from api.config import settings
from api.db import engine

HERE = Path(__file__).resolve().parent / "guidance"
MODEL = "intfloat/multilingual-e5-small"
DIM = 384
TABLE = "guidance_passages"


@dataclass(frozen=True)
class Passage:
    id: str
    lang: str
    hazard: str
    source: str
    page: int
    section: str
    text: str
    title: str
    publisher: str
    url: str
    score: float | None = None

    @property
    def embedded_text(self) -> str:
        """The section heading carries meaning a bullet leaves out ("treatment of sunstroke")."""
        return f"{self.section}: {self.text}"

    @property
    def sha(self) -> str:
        return hashlib.sha256(f"{MODEL}\n{self.embedded_text}".encode()).hexdigest()[:16]


@lru_cache
def sources() -> dict[str, dict]:
    with open(HERE / "sources.toml", "rb") as f:
        return {s["id"]: s for s in tomllib.load(f)["source"]}


def passages() -> list[Passage]:
    out = []
    for lang in ("en", "hi", "mr"):
        with open(HERE / f"{lang}.toml", "rb") as f:
            items = tomllib.load(f)["passage"]
        for n, p in enumerate(items, start=1):
            src = sources()[p["source"]]
            if src["lang"] != lang:
                raise ValueError(f"{lang}.toml passage {n}: source {p['source']} is {src['lang']}")
            out.append(
                Passage(
                    id=f"{p['source']}-{n:03d}",
                    lang=lang,
                    hazard=src["hazard"],
                    source=p["source"],
                    page=p["page"],
                    section=p["section"],
                    text=" ".join(p["text"].split()),
                    title=src["title"],
                    publisher=src["publisher"],
                    url=src["url"],
                )
            )
    return out


# --- Embeddings -----------------------------------------------------------------------------


@lru_cache(maxsize=1)
def _model():
    from transformers import AutoModel, AutoTokenizer

    cache = settings.data_dir / "hf"
    tokenizer = AutoTokenizer.from_pretrained(MODEL, cache_dir=cache)
    model = AutoModel.from_pretrained(MODEL, cache_dir=cache)
    model.eval()
    return tokenizer, model


def embed(texts: list[str], kind: str = "query") -> np.ndarray:
    """Unit vectors, one row per text. e5 wants 'query: ' or 'passage: ' in front."""
    import torch

    tokenizer, model = _model()
    rows = []
    for i in range(0, len(texts), 32):
        batch = [f"{kind}: {t}" for t in texts[i : i + 32]]
        enc = tokenizer(batch, padding=True, truncation=True, max_length=256, return_tensors="pt")
        with torch.no_grad():
            hidden = model(**enc).last_hidden_state
        mask = enc["attention_mask"].unsqueeze(-1).float()
        mean = (hidden * mask).sum(1) / mask.sum(1)
        rows.append(torch.nn.functional.normalize(mean, dim=1).numpy())
    return np.vstack(rows) if rows else np.zeros((0, DIM), dtype=np.float32)


def _literal(vector: np.ndarray) -> str:
    return "[" + ",".join(f"{x:.6f}" for x in vector) + "]"


# --- Table ----------------------------------------------------------------------------------


def create(conn) -> None:
    conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    conn.execute(
        text(
            f"""
            CREATE TABLE IF NOT EXISTS {TABLE} (
                id text PRIMARY KEY, lang text NOT NULL, hazard text NOT NULL,
                source text NOT NULL, page integer, section text, body text NOT NULL,
                sha text NOT NULL, embedding vector({DIM}) NOT NULL
            )
            """
        )
    )


def build() -> dict[str, int]:
    """Embed new or changed passages, drop removed ones."""
    wanted = {p.id: p for p in passages()}
    with engine.begin() as conn:
        create(conn)
        have = dict(conn.execute(text(f"SELECT id, sha FROM {TABLE}")).all())
        stale = [i for i in have if i not in wanted]
        todo = [p for i, p in wanted.items() if have.get(i) != p.sha]
        if stale:
            conn.execute(text(f"DELETE FROM {TABLE} WHERE id = ANY(:ids)"), {"ids": stale})
        vectors = embed([p.embedded_text for p in todo], "passage")
        for p, v in zip(todo, vectors, strict=True):
            conn.execute(
                text(
                    f"""
                    INSERT INTO {TABLE} (id, lang, hazard, source, page, section, body, sha,
                                         embedding)
                    VALUES (:id, :lang, :hazard, :source, :page, :section, :body, :sha,
                            CAST(:v AS vector))
                    ON CONFLICT (id) DO UPDATE SET lang = EXCLUDED.lang,
                        hazard = EXCLUDED.hazard, source = EXCLUDED.source,
                        page = EXCLUDED.page, section = EXCLUDED.section,
                        body = EXCLUDED.body, sha = EXCLUDED.sha, embedding = EXCLUDED.embedding
                    """
                ),
                {
                    "id": p.id,
                    "lang": p.lang,
                    "hazard": p.hazard,
                    "source": p.source,
                    "page": p.page,
                    "section": p.section,
                    "body": p.text,
                    "sha": p.sha,
                    "v": _literal(v),
                },
            )
        total = conn.execute(text(f"SELECT count(*) FROM {TABLE}")).scalar()
    return {"embedded": len(todo), "removed": len(stale), "total": total}


def ready(conn) -> bool:
    return bool(conn.execute(text("SELECT to_regclass(:t) IS NOT NULL"), {"t": TABLE}).scalar())


PHASE_BONUS = 0.03  # cosine; about the gap between a near miss and the right passage
WORD_WEIGHT = 0.05  # share of the question's words found in a passage, added to its cosine
CANDIDATES = 20  # nearest passages re-ranked by words and phase

# Words that mean the same thing in the guidance and in questions. A question using one is
# searched with all of them (the sheets say सनस्ट्रोक where people say उष्माघात or लू).
SAME_MEANING = [
    ("heat stroke", "heatstroke", "sunstroke", "उष्माघात", "सनस्ट्रोक", "लू लग", "उष्मा घात"),
    ("drink", "drinks", "पेय", "पीना", "पिएं", "प्या"),
    ("clothes", "dress", "wear", "कपड़े", "कपडे", "पहनें", "घाला"),
    ("workers", "worker", "labourers", "employees", "मजदूर", "श्रमिक", "कामगार", "कर्मचारी"),
    ("tap water", "नल का पानी", "नळाचे पाणी"),
    ("food", "खाना", "भोजन", "अन्न"),
]
STOP = {
    "what",
    "should",
    "do",
    "does",
    "the",
    "an",
    "to",
    "in",
    "of",
    "during",
    "is",
    "it",
    "can",
    "how",
    "my",
    "me",
    "for",
    "and",
    "or",
    "with",
    "if",
    "are",
    "there",
    "any",
    "when",
    "which",
    "that",
    "this",
    "was",
    "be",
    "from",
    "into",
    "on",
    "at",
    "you",
    "your",
    "someone",
    "help",
    "क्या",
    "करें",
    "करना",
    "चाहिए",
    "है",
    "हैं",
    "में",
    "के",
    "की",
    "का",
    "को",
    "से",
    "पर",
    "लिए",
    "कैसे",
    "समय",
    "काय",
    "करावे",
    "आहे",
    "कसे",
    "मध्ये",
    "आणि",
    "किंवा",
    "झाल्यास",
}


def expand(question: str) -> str:
    from assistant.understand import normalise

    text = normalise(question)
    extra = [w for group in SAME_MEANING if any(normalise(g) in text for g in group) for w in group]
    return question if not extra else f"{question} ({', '.join(extra)})"


def word_share(question: str, passage: str) -> float:
    """Share of the question's content words that appear in the passage (prefix match, so
    'drink' finds 'drinks' and 'पुराच्या' finds 'पुराचे')."""
    from assistant.understand import normalise

    words = [
        w for w in normalise(question).replace("/", " ").split() if len(w) >= 3 and w not in STOP
    ]
    if not words:
        return 0.0
    body = normalise(passage)
    hits = sum(w[: max(4, len(w) - 2)] in body for w in words)
    return hits / len(words)


def _section_phase(section: str) -> str | None:
    from assistant.understand import find_phase

    s = section.lower()
    if "likely to hit" in s or "prepare to evacuate" in s:
        return "before"
    if "in the flood situation" in s or "leave your home" in s:
        return "during"
    return find_phase(section)


def search(
    conn, question: str, lang: str, hazard: str | None, k: int = 3
) -> tuple[list[Passage], bool]:
    """Best passages and whether they had to come from English (none in `lang`). A question
    about before, during or after an event prefers passages from that part of the guidance."""
    from assistant.understand import find_phase

    phase = find_phase(question)
    question = expand(question)
    by_id = {p.id: p for p in passages()}
    use = lang
    count = conn.execute(
        text(
            f"SELECT count(*) FROM {TABLE} WHERE lang = :l "
            "AND (CAST(:h AS text) IS NULL OR hazard = :h)"
        ),
        {"l": lang, "h": hazard},
    ).scalar()
    fallback = count == 0 and lang != "en"
    if fallback:
        use = "en"
    q = _literal(embed([question], "query")[0])
    rows = conn.execute(
        text(
            f"""
            SELECT id, 1 - (embedding <=> CAST(:q AS vector)) AS score FROM {TABLE}
            WHERE lang = :l AND (CAST(:h AS text) IS NULL OR hazard = :h)
            ORDER BY embedding <=> CAST(:q AS vector) LIMIT :k
            """
        ),
        {"q": q, "l": use, "h": hazard, "k": max(k, CANDIDATES)},
    ).all()
    found = []
    for row in rows:
        p = by_id.get(row.id)
        if p is None:
            continue
        score = float(row.score) + WORD_WEIGHT * word_share(question, p.embedded_text)
        if phase and _section_phase(p.section) == phase:
            score += PHASE_BONUS
        found.append(Passage(**{**p.__dict__, "score": round(score, 4)}))
    found.sort(key=lambda p: -p.score)
    return found[:k], fallback


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--build", action="store_true")
    parser.add_argument("--search")
    parser.add_argument("--lang", default="en")
    parser.add_argument("--hazard")
    parser.add_argument("-k", type=int, default=3)
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    if args.build:
        print(build())
    if args.search:
        with engine.connect() as conn:
            found, fallback = search(conn, args.search, args.lang, args.hazard, args.k)
        if fallback:
            print("(no passages in this language for that hazard: English shown)")
        for p in found:
            print(f"{p.score:.3f}  {p.id}  p{p.page}  {p.text}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

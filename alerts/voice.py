"""Spoken alerts with Meta's MMS-TTS voices (Stage 16).

facebook/mms-tts-eng, -hin and -mar: VITS models from the Massively Multilingual Speech project,
run on the CPU through Hugging Face transformers. They download once (about 145 MB each) into
data/hf/ and then work offline. Licence CC-BY-NC 4.0: fine for this non-commercial prototype,
not for a commercial service (docs/data_log.md).

Each model knows a fixed set of characters. Text is lower-cased for English, a few Marathi
letters the model lacks are replaced by their nearest (ऑ by ओ), and anything else outside the
set, such as digits and punctuation, becomes a pause. That is why templates write numbers in
words in their spoken lines.

Sentences are spoken one at a time with a short pause between them, with a fixed random seed,
so the same text always gives the same audio. Files are cached by a hash of model and text.
"""

import hashlib
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

import numpy as np

from api.config import settings

MODEL_DIR = settings.data_dir / "hf"
AUDIO_DIR = settings.data_dir / "alerts" / "audio"
PAUSE_S = 0.35
SUBSTITUTE = {
    "mr": {"ऑ": "ओ", "ॉ": "ो", "ॅ": "े", "ँ": "ं"},  # not in the Marathi model's alphabet
}
BREAK = re.compile(r"(?<=[.!?।:])\s+")


def available() -> bool:
    try:
        import torch  # noqa: F401
        import transformers  # noqa: F401
    except ImportError:
        return False
    return True


@lru_cache(maxsize=3)
def load(model_name: str):
    from transformers import AutoTokenizer, VitsModel

    tokenizer = AutoTokenizer.from_pretrained(model_name, cache_dir=MODEL_DIR)
    model = VitsModel.from_pretrained(model_name, cache_dir=MODEL_DIR)
    model.eval()
    return tokenizer, model


def clean(text: str, lang: str, alphabet: set[str]) -> str:
    """Text the model can read: its own characters only, the rest as spaces."""
    text = unicodedata.normalize("NFC", text)  # ज़ as ज + nukta, as the models spell it
    if lang == "en":
        text = text.lower()
    for old, new in SUBSTITUTE.get(lang, {}).items():
        text = text.replace(old, new)
    kept = "".join(c if c in alphabet else " " for c in text)
    return re.sub(r"\s+", " ", kept).strip()


def sentences(text: str) -> list[str]:
    return [s for s in BREAK.split(text.strip()) if s.strip()]


def synthesize(text: str, lang: str, model_name: str) -> tuple[np.ndarray, int]:
    import torch

    tokenizer, model = load(model_name)
    alphabet = set(tokenizer.get_vocab())
    rate = model.config.sampling_rate
    pause = np.zeros(int(PAUSE_S * rate), dtype=np.float32)
    parts = []
    for sentence in sentences(text):
        said = clean(sentence, lang, alphabet)
        if not said:
            continue
        torch.manual_seed(0)
        with torch.no_grad():
            wave = model(**tokenizer(said, return_tensors="pt")).waveform[0].numpy()
        parts += [wave.astype(np.float32), pause]
    if not parts:
        raise ValueError("nothing to say")
    return np.concatenate(parts[:-1]), rate


def audio_path(text: str, lang: str, model_name: str) -> Path:
    key = hashlib.sha256(f"{model_name}\n{lang}\n{text}".encode()).hexdigest()[:20]
    return AUDIO_DIR / f"{lang}-{key}.wav"


def speak(text: str, lang: str, model_name: str) -> Path:
    """A WAV file of `text` (16 kHz, 16-bit), made once and then reused."""
    import soundfile as sf

    path = audio_path(text, lang, model_name)
    if not path.exists():
        wave, rate = synthesize(text, lang, model_name)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".part")
        sf.write(tmp, wave, rate, subtype="PCM_16", format="WAV")
        tmp.replace(path)
    return path

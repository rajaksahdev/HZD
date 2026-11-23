# Alert templates, voice and picture cards (Stage 16)

Plan: "Alert templates in English, Hindi and Marathi; native-speaker review; text-to-speech;
picture and colour cards." Done when: "One alert renders in three languages with audio."

**Status:** one signed alert renders in English, Hindi and Marathi with a picture card and audio
(the demo uses a real heat alert from the 23 October 2025 forecast). **The Hindi and Marathi
templates are drafts:** no native speaker has reviewed them yet. Review sheets are ready in
`docs/review/`.

## How it works

The signed alert (Stage 13) carries no words: a hazard, a level, a ward and an `action_code`
such as `HEAT_LIMIT_SUN`. `alerts/render.py` turns one message into what a person reads and
hears, from template files:

| File | Holds |
|---|---|
| `alerts/templates/en.toml` | English, the source text the team writes |
| `alerts/templates/hi.toml`, `mr.toml` | Hindi and Marathi, same keys |
| `alerts/templates/wards.toml` | ward letters and directions in Devanagari, and the best-known area of each ward (K/W: Andheri West) |
| `alerts/templates/reviews.json` | who signed off which language, and the SHA-256 of what they signed (created by the first sign-off) |

Each message renders to an `AlertText` (shared schema 1.4): headline, validity, instruction,
notes (TEST, low trust, unreviewed translation), footer (emergency numbers, "follow official
instructions"), pictures with captions, the level's colour, and a separate **spoken** text.

- **Spoken text** has numbers in words ("from noon to four in the afternoon") and relative days
  ("until midnight tomorrow"), because the voices cannot read digits. Hindi and Marathi spoken
  text contains no digits or Latin letters (tested).
- **Ward names** are shown as `K/West (Andheri West)`, `के/पश्चिम वार्ड (अंधेरी पश्चिम)`,
  `के/पश्चिम विभाग (अंधेरी पश्चिम)`. BMC ward letters alone mean little to most people, so the
  area name comes with them.
- **Validity** in the reader's language: `Until midnight, Tuesday 19 August`, `मंगळवार 19
  ऑगस्ट, मध्यरात्री पर्यंत`. An expiry at 00:00 is shown as midnight of the day before.

## Review by a native speaker

A language counts as reviewed only while its templates are exactly what the reviewer signed:
the sign-off stores a SHA-256 of the language's templates and ward names, and any later edit
turns it back to "changed since … reviewed it".

```bash
python -m alerts.render --check                         # missing keys, placeholders, status
python -m alerts.render --sheet mr --out docs/review/mr.md
python -m alerts.render --samples --audio               # every kind of message, with audio
python -m alerts.render --sign-off mr --reviewer "NAME"
```

The sheet lists every template line beside the English, every ward name, and six whole
messages (alert, update, cancel; flood and heat; high and low trust), and asks the reviewer to
listen to the audio too.

**Rule:** TEST alerts render in all three languages, marked "not yet checked by a native
speaker". A live alert renders only in English (the source) and in languages whose sign-off
still matches; the others are left out of the CAP file and the API answers 409.

## Voice

Meta's MMS-TTS voices (`facebook/mms-tts-eng`, `-hin`, `-mar`), VITS models run on the CPU with
Hugging Face `transformers` (`alerts/voice.py`). They download once, about 145 MB each, into
`data/hf/`, and then work offline. Licence CC BY-NC 4.0: fine for this non-commercial prototype,
not for a commercial service (`docs/data_log.md`). Chosen over eSpeak NG (robotic, a system
install on each laptop) and Google gTTS (sends every alert to Google, unofficial service).

- Each model knows a fixed alphabet. English is lower-cased; the Marathi model has no `ऑ`, so it
  is read as `ओ`; anything else outside the alphabet becomes a pause.
- Sentences are spoken one at a time with a 0.35 s pause and a fixed seed, so the same text
  always gives the same audio. Files are cached by a hash of model and text in
  `data/alerts/audio/`.
- One alert is about 30 to 35 seconds of audio, 16 kHz WAV, about 1 MB. Making it took 9 s on
  this laptop's CPU for 36 s of Marathi, once the voice was loaded.

**How clear is it?** No native speaker has listened yet. As a rough, one-off check, the demo
alert's audio was transcribed back with OpenAI Whisper (small) and compared word by word with
the text (scratch script, not part of the repo):

| Language | Whole message | Notes |
|---|---|---|
| English | 72% of words matched | "Valid until…" was misheard every time, so the line now says "The alert holds until…", which came back word for word. "Orange alert" inside the full message was heard as "angel art"; alone it was heard right. |
| Hindi | 71% | Close to the text; most differences are Whisper's spelling (प्रिक्षन for परीक्षण). |
| Marathi | 14% whole, 58% sentence by sentence | Whisper-small breaks down on long Marathi audio. Sentence by sentence it heard most words, spelled loosely; the weakest phrase was the English loanword ऑरेंज अलर्ट. |

These numbers measure Whisper as much as the voice. They are a reason to have native speakers
listen, not a substitute for it.

## Picture and colour cards

`alerts/card.py` draws a portrait SVG, 1080 × 1350, for sharing as an image: a band in the
level's colour with the level in words and a hazard picture, the headline, the validity, the
notes, two or three action pictures with captions (avoid underpasses, keep documents ready,
move to a higher floor, do not walk through water, avoid the midday sun, drink water, stay in
the shade, get help if dizzy, alert ended), the instruction, and the emergency numbers
(112, BMC disaster helpline 1916). The level is always written as well as coloured. A TEST
message carries a large watermark.

SVG rather than PNG: browsers shape Devanagari correctly with the reader's own fonts (Nirmala
UI on Windows, Noto Sans Devanagari on Linux and Android). Pillow on this setup has no libraqm
and would draw conjuncts wrongly. Telegram (Stage 18) needs a PNG; that will be made by
rendering the SVG in a browser.

## CAP and API

- **CAP 1.2:** one `<info>` per language (`en-IN`, `hi-IN`, `mr-IN`) with headline,
  description (validity and notes), instruction and contact, plus the template hash and review
  flag as parameters. The heat alert, a cancel and a live (English-only) message were checked
  against the OASIS CAP 1.2 schema with `xmlschema`: all valid.
- **API:** `GET /v1/alerts/{id}/text?lang=`, `/card.svg?lang=`, `/audio.wav?lang=` (the first
  request makes the audio, later ones read it from disk), and `GET /v1/languages` (review status
  per language).
- **Map:** the HazardLens alerts list has an English / हिन्दी / मराठी switch (or `?lang=mr`);
  each alert shows its text, an audio player and a link to its picture card.
- **Engine:** `--at TIME` runs the rules as at a chosen time, for hindcasts computed long after
  the day (the demo issues the 23 October 2025 heat alerts as on the evening of 22 October).

## Limits

- **Not reviewed.** The Hindi and Marathi text was written without a native speaker. Until a
  sign-off, nothing in those languages can go out on a live alert.
- **Voice quality is fair, not good.** MMS-TTS is trained on Bible readings: it reads plainly but
  stumbles on English loanwords (ऑरेंज अलर्ट, सबवे) and BMC ward letters. A reviewer may prefer
  Marathi words for the spoken level (नारंगी इशारा), which the templates would need as a separate
  spoken key.
- **Non-commercial licence** for the voices.
- **Heat and flood only.** Landslide risk sends no alerts (Stage 15), so it has no templates.
- **Area names** are one locality per ward; large wards (K/E, P/N, S) cover several better-known
  places.

## Reproduce

```bash
python -m alerts.render --check
python -m alerts.render --samples --audio --out data/alerts/samples
python -m scripts.demo            # the "voice" step: a real heat alert in three languages
pytest tests/test_render.py
```

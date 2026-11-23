# Assistant (Stage 17)

Plan: "Risk questions answered from fixed templates using the live API; general advice through
retrieval over official guidance with sources shown; pgvector." Done when: "20 test questions
answered correctly per language."

**Status: close, not fully met.** On the 20-per-language test set, frozen before any code,
the first run answered 57 of 60 (English 19, Hindi 20, Marathi 18). A second set of 10 per
language, written before the fixes, scored 29 of 30. The weak spot is the same in every
language: heatstroke first aid and "what to drink" questions, where the right passage ranks
fourth or fifth. Details below.

## What it does

Ask in English, Hindi or Marathi, on the map (Ask box) or at `GET /v1/ask?q=` / `POST /v1/ask`.

| Intent | Example | Answer |
|---|---|---|
| risk | "कल कुर्ला में जलभराव होगा क्या?" | Level, value and action per hazard for the ward, from `/v1/wards/{id}/risk`; says so when the latest run is not for the day asked |
| shelter | "Nearest hospital from Malad" | Shelter candidate and hospital with road distance, from `/v1/wards/{id}/impact` (Stage 12) |
| alerts | "वरळीसाठी काही इशारा दिला आहे का?" | HazardLens alerts (Stage 16 headline in the question's language) and official SACHET alerts (Stage 14) |
| advice | "पुरानंतर नळाचे पाणी प्यावे का?" | Three passages of official guidance, word for word, with title, publisher, page and link |
| clarify | "Will it flood tomorrow?" | Asks which area or ward |
| unknown | "Who won the cricket match?" | Says what it can answer |

**Nothing is generated freely.** No language model writes any answer. Risk, shelter and alert
answers are fixed sentences (`assistant/templates/{en,hi,mr}.toml`) filled with values the
API returns, plus the Stage 16 action texts. Advice answers quote official passages
unchanged. This follows the security checklist: "Risk answers come from templates, never free
LLM text."

## How it works

1. **Understanding** (`assistant/understand.py`), by rules, no model:
   - **Language:** from the script, then Marathi or Hindi function words and endings (the
     letter ळ, पाणी against पानी, -ावे, -ाचे).
   - **Place:** the ward ids (`K/E`, `ward A`, `के/पश्चिम वार्ड`), the 24 area names of
     Stage 16, and 185 more names for localities in three languages (`assistant/places.toml`). Longer
     names win ("Andheri West" is K/W; "Andheri" alone is K/E and K/W). Marathi endings are
     handled, including oblique forms: कुर्ल्यात is Kurla, वांद्र्यासाठी is Bandra.
   - **Hazard, day and intent:** from word lists, plus whether the question is about before,
     during or after an event.
2. **Risk, shelter and alerts** read the API through four routes only: ward risk, ward impact,
   alerts and official alerts. Inside the API these are the same route functions the map calls.
3. **Advice** searches 234 official passages (`assistant/guidance/`) stored in **pgvector**
   with `intfloat/multilingual-e5-small` embeddings (MIT licence, CPU, 470 MB download):
   - It searches in the question's language and hazard. Landslides have no Hindi or Marathi
     guidance in our sources, so those questions get the English passages, with a note.
   - Ranking: the 20 nearest passages are re-ranked by the share of the question's words
     they contain (+0.05) and by matching the asked phase (+0.03).
   - A small glossary links words people use to words in the guidance (उष्माघात and
     सनस्ट्रोक, tap water and नळाचे पाणी).

The database image now adds pgvector to PostGIS (`docker/db/Dockerfile`). Existing data is
kept, because the PostgreSQL and PostGIS versions are the same.

## Official guidance used

| Source | Language | Hazard | Passages | How obtained |
|---|---|---|---|---|
| IMD Raipur, Heat wave: Dos and Don'ts | English | heat | 37 | extracted from the PDF |
| NCDC (MoHFW), Public Health Advisory: Extreme Heat | English | heat | 8 | extracted from the PDF |
| NDMA, Floods and Urban Floods Do's and Don'ts (via IMD Srinagar) | English | flood | 32 | extracted from the PDF |
| NDMA, Floods: Emergency Kit (ndma.gov.in) | English | flood | 1 | copied from the page |
| NDMA, Landslide Do's and Dont's (via IMD Srinagar) | English | landslide | 13 | extracted from the PDF |
| IMD Agromet, उष्ण लहर के लिए क्या करें और क्या न करें | Hindi | heat | 37 | **typed from page images** |
| IMD Agromet, बाढ़ के लिए क्या करें और क्या न करें | Hindi | flood | 35 | **typed from page images** |
| IMD Agromet, उष्णतेच्या लाटेच्या परिस्थीतीत काय करावे… | Marathi | heat | 36 | **typed from page images** |
| IMD Agromet, पूर परिस्थितीत :- काय करावे… | Marathi | flood | 35 | **typed from page images** |

- **Typed by hand.** The Hindi and Marathi PDFs use fonts whose text layer is garbled: लिए
  comes out as ललए. So Claude typed each passage from rendered page images. **A native speaker
  should check them against the PDFs**, together with the Stage 16 review sheets.
- **Page numbers checked.** The English page numbers were checked against the PDFs by script.
- **Left out:** farming, livestock, construction and environment items, which are not advice
  for a Mumbai resident in an emergency.
- **Not found:**
  - BMC and Maharashtra SDMA guidance in Marathi.
  - Landslide guidance in Hindi and Marathi.
  - The NIDM multi-language "Do's and Don'ts", whose site serves a certificate for the wrong
    name, so it was not downloaded.

**Permission.** NDMA's terms of use say its material "may be reproduced free of charge after
taking proper permission by sending a mail to us", accurately and with the source
acknowledged. The repository is to be kept private until permission is granted. A draft email
is at the end of this page.

## Evaluation

`python -m assistant.eval --set dev|test|test2 [--report FILE]` answers each question through
the HTTP API. It detects the language from the question (no hint) and checks language,
intent, wards, hazard, day, that a risk answer names every ward, and that an advice answer
quotes at least one expected phrase.

| Set | Written | Questions | Result |
|---|---|---|---|
| dev | while building; used for tuning | 28 | 28 of 28 |
| test | before any assistant code (SHA-256 `2d02f45c`) | 20 per language | **first run 57 of 60** (en 19, hi 20, mr 18) |
| test2 | after the first test run, before the fixes it prompted (`09740aff`) | 10 per language | **first run 29 of 30** (en 10, hi 9, mr 10) |
| test, again | after the fixes, so no longer held out | 20 per language | 58 of 60 (en 19, hi 20, mr 19) |

**What the first test run showed, and what changed:**
- **Language:** a Marathi question with no common Marathi words was taken for Hindi. Fixed
  with Marathi letters and endings.
- **Heatstroke questions:** they missed the treatment section because the sheets say
  सनस्ट्रोक. A glossary and the word re-ranking helped in Marathi, but the misses on
  English "what to drink" and on heatstroke first aid remain.

**Honest limits of these numbers.** The same person (Claude) wrote the questions, the labels
and the rules. The test sets were frozen before the code they measure, but their author knew
the guidance and the rules' design. The expected phrases were written after reading the
guidance sheets. A fair test needs questions from people who have not seen the system: ask
classmates and the native-speaker reviewers for 20 questions each, in their own words.

## Limits

- **Rules, not a model.** Questions phrased in unexpected ways, with typos, in Hinglish
  (Roman-script Hindi) or mixing languages will often be marked unknown or answered in
  English.
- **One ward per name.** Large wards and localities that span wards are approximations.
- **Risk is only as current as the runs.** The answer says when the latest run is not for
  today; the cron job must keep runs fresh.
- **Guidance is short and generic,** written for India as a whole. Nothing is specific to
  BMC.
- **Embedding scores cluster.** Cosine similarities sit between 0.84 and 0.90, so ranking
  leans on the word re-ranking. A larger embedding model, or a reranker, is the next step if
  advice quality matters.

## Reproduce

```bash
docker compose up -d --build db redis        # PostGIS with pgvector
python -m assistant.retrieve --build         # embed the guidance (first run downloads 470 MB)
python -m assistant.eval --set test --report data/demo/assistant_test.md
pytest tests/test_assistant.py
```

## Draft: request to reproduce NDMA guidance

> To: NDMA (address from https://ndma.gov.in/en/contact-us)
> Subject: Permission to reproduce Do's and Don'ts in a student disaster-warning prototype
>
> Dear Sir or Madam,
>
> We are students at [college], building HazardLens, a non-commercial decision-support
> prototype for flood, heat and landslide warnings in Mumbai, as our final-year project. We
> would like to quote NDMA's Do's and Don'ts on floods, urban floods, heat waves and
> landslides, word for word and with NDMA named as the source on every answer, in a
> question-answering tool that is not public. We would also like permission for the
> versions published by IMD.
>
> May we reproduce this material for the project? We will not change the text and will remove
> it on request.
>
> Yours faithfully, [names, college, guide's name and contact]

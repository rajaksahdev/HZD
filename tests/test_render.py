"""Stage 16: alert text in three languages, review sign-off, picture cards, voice and CAP."""

import json
import re
import wave
from datetime import UTC, datetime, timedelta, timezone
from xml.etree import ElementTree as ET

import numpy as np
import pytest
from fastapi.testclient import TestClient

from alerts import cap, card, engine, render, voice
from api import main
from api.schemas import Alert, Hazard, MessageType, Severity, Trust

IST = timezone(timedelta(hours=5, minutes=30))


def sample(**change) -> Alert:
    return render.samples()[0].model_copy(update=change)


@pytest.fixture
def no_reviews(tmp_path, monkeypatch):
    monkeypatch.setattr(render, "REVIEWS", tmp_path / "reviews.json")
    return tmp_path / "reviews.json"


@pytest.mark.parametrize("lang", render.LANGUAGES)
def test_every_kind_of_message_renders(lang, no_reviews):
    assert render.problems(lang) == []
    for alert in render.samples():
        text = render.render(alert, lang)
        assert text.headline and text.instruction and text.speech
        assert text.cap_language == f"{lang}-IN"
        assert len(text.captions) == len(text.pictograms) >= 1
        assert (text.until is None) == (alert.message_type == MessageType.CANCEL)


@pytest.mark.parametrize("lang", ["hi", "mr"])
def test_spoken_text_has_no_digits_or_latin_letters(lang, no_reviews):
    for alert in render.samples():
        speech = render.render(alert, lang).speech
        assert not re.search(r"[0-9A-Za-z]", speech), speech


def test_english_speech_has_no_digits(no_reviews):
    for alert in render.samples():
        assert not re.search(r"[0-9]", render.render(alert, "en").speech)


def test_every_engine_action_has_words_pictures_and_cap_responses():
    codes = set(engine.ACTION.values()) | {engine.ALL_CLEAR}
    for code in codes:
        assert code in render.PICTOGRAMS and code in cap.RESPONSES
        for lang in render.LANGUAGES:
            assert code in render.templates(lang)["actions"]
    pictures = {p for ps in render.PICTOGRAMS.values() for p in ps}
    assert pictures <= set(card.ICONS)
    assert pictures <= set(render.templates("en")["pictograms"])


def test_ward_names():
    assert render.place("K-W", "en") == "K/West (Andheri West)"
    assert render.place("K-W", "en", spoken=True) == "kay West, Andheri West"
    assert render.place("K-W", "hi") == "के/पश्चिम वार्ड (अंधेरी पश्चिम)"
    assert render.place("H-E", "mr", spoken=True) == "एच पूर्व विभाग, वांद्रे पूर्व"
    assert render.place("A", "en") == "A (Colaba)"
    areas = render.wards()["areas"]
    assert len(areas) == 24 and all(set(n) == set(render.LANGUAGES) for n in areas.values())


def test_validity_in_words():
    issued = datetime(2025, 8, 18, 18, 0, tzinfo=IST)
    midnight = datetime(2025, 8, 20, 0, 0, tzinfo=IST)  # the end of Tuesday 19 August
    en, mr = render.templates("en"), render.templates("mr")
    assert render.until_text(en, midnight) == "Until midnight, Tuesday 19 August"
    assert render.until_spoken(en, midnight, issued) == "The alert holds until midnight tomorrow."
    assert render.until_spoken(mr, midnight, issued) == "हा इशारा उद्या मध्यरात्रीपर्यंत लागू आहे."
    evening = datetime(2025, 8, 21, 18, 30, tzinfo=IST)
    assert render.until_text(en, evening) == "Until 18:30, Thursday 21 August"
    assert render.until_spoken(en, evening, issued) == "The alert holds until evening on Thursday."
    assert render.until_spoken(mr, evening, issued) == "हा इशारा गुरुवारी संध्याकाळपर्यंत लागू आहे."


def test_test_and_low_trust_notes(no_reviews):
    red = render.samples()[1]  # red flood, low trust
    text = render.render(red, "hi")
    assert text.notes[0] == render.templates("hi")["text"]["test"]
    assert render.templates("hi")["text"]["low_trust"] in text.notes
    assert render.templates("hi")["text"]["unreviewed"] in text.notes
    assert text.colour == "#c62828" and not text.reviewed
    english = render.render(red.model_copy(update={"trust": Trust.HIGH}), "en")
    assert len(english.notes) == 1  # TEST only: English is the source, never "unreviewed"


def test_live_alerts_only_in_reviewed_languages(no_reviews):
    live = sample(is_test=False)
    with pytest.raises(render.UnreviewedLanguage):
        render.render(live, "mr")
    texts, skipped = render.render_all(live)
    assert list(texts) == ["en"] and len(skipped) == 2
    render.sign_off("mr", "A Reviewer")
    texts, skipped = render.render_all(live)
    assert list(texts) == ["en", "mr"] and texts["mr"].reviewed and texts["mr"].notes == []


def test_a_sign_off_lapses_when_the_templates_change(no_reviews):
    record = render.sign_off("hi", "A Reviewer")
    assert render.review_status("hi") == (True, f"reviewed by A Reviewer on {record['date']}")
    no_reviews.write_text(json.dumps({"hi": record | {"sha256": "0" * 64}}), "utf-8")
    ok, status = render.review_status("hi")
    assert not ok and status.startswith("changed since A Reviewer")
    with pytest.raises(ValueError):
        render.sign_off("hi", "  ")


def test_review_sheet_lists_every_key_and_whole_messages(no_reviews):
    sheet = render.review_sheet("mr")
    assert "`headline.alert_flood`" in sheet and "| K-W |" in sheet
    assert sheet.count("### ") == len(render.samples())
    with pytest.raises(ValueError):
        render.review_sheet("en")


def test_picture_card(no_reviews):
    alert = sample()
    for lang in render.LANGUAGES:
        svg = card.svg(alert, render.render(alert, lang))
        root = ET.fromstring(svg)
        assert root.get("lang") == lang and root.get("width") == "1080"
        assert "#ef6c00" in svg and ">TEST</text>" in svg
    live = sample(is_test=False)
    assert ">TEST</text>" not in card.svg(live, render.render(live, "en"))


def test_wrap_keeps_lines_inside_the_width():
    words = render.templates("mr")["actions"]["HEAT_STAY_COOL"]["text"]
    lines = card.wrap(words, 34, 960)
    assert len(lines) > 1 and " ".join(lines) == words
    assert all(card.text_width(line, 34) <= 960 for line in lines)
    assert card.wrap(words, 34, 960, 2)[-1].endswith("…")


def test_cap_has_one_info_per_language(no_reviews):
    alert = sample(signature="c2lnbmF0dXJl")
    ns = {"c": cap.NS}
    root = ET.fromstring(cap.to_cap(alert, "K/W", [], []))
    infos = root.findall("c:info", ns)
    assert [i.findtext("c:language", namespaces=ns) for i in infos] == ["en-IN", "hi-IN", "mr-IN"]
    assert infos[1].findtext("c:headline", namespaces=ns).startswith("TEST. ऑरेंज अलर्ट")
    assert infos[2].findtext("c:event", namespaces=ns) == "पाणी साचणे"
    tags = [child.tag.split("}")[1] for child in infos[0]]
    assert tags.index("headline") < tags.index("description") < tags.index("instruction")
    live = ET.fromstring(cap.to_cap(sample(signature="x", is_test=False), "K/W", [], []))
    assert len(live.findall("c:info", ns)) == 1


def test_voice_text_cleaning():
    alphabet = set("ओरेंज अलर्ट ") | set("abcdefghijklmnopqrstuvwxyz '")
    assert voice.clean("ऑरेंज अलर्ट: 12", "mr", alphabet) == "ओरेंज अलर्ट"
    assert voice.clean("Orange alert, ward K/West.", "en", alphabet) == "orange alert ward k west"
    assert voice.sentences("एक। दोन. three: four") == ["एक।", "दोन.", "three:", "four"]


def test_speak_writes_a_wav_once(tmp_path, monkeypatch):
    monkeypatch.setattr(voice, "AUDIO_DIR", tmp_path)
    calls = []

    def fake(text, lang, model):
        calls.append(text)
        return np.zeros(16000, dtype=np.float32), 16000

    monkeypatch.setattr(voice, "synthesize", fake)
    first = voice.speak("नमस्ते", "hi", "facebook/mms-tts-hin")
    again = voice.speak("नमस्ते", "hi", "facebook/mms-tts-hin")
    assert first == again and len(calls) == 1
    with wave.open(str(first)) as w:
        assert w.getframerate() == 16000 and w.getnframes() == 16000


def test_api_text_card_and_audio(tmp_path, monkeypatch, no_reviews):
    alert = sample(
        alert_id="heat-K-W-20251023-abc123",
        hazard=Hazard.HEAT,
        severity=Severity.ORANGE,
        action_code="HEAT_LIMIT_SUN",
    )
    monkeypatch.setattr(main, "has_table", lambda conn, name: True)
    monkeypatch.setattr(
        main, "messages", lambda conn, alert_id: [alert] if alert_id == alert.alert_id else []
    )
    monkeypatch.setattr(voice, "AUDIO_DIR", tmp_path)
    monkeypatch.setattr(voice, "available", lambda: True)
    monkeypatch.setattr(
        voice, "synthesize", lambda t, lang, m: (np.zeros(800, dtype=np.float32), 16000)
    )
    main.app.dependency_overrides[main.get_conn] = lambda: None
    try:
        client = TestClient(main.app)
        base = f"/v1/alerts/{alert.alert_id}"
        text = client.get(f"{base}/text", params={"lang": "mr"})
        assert text.status_code == 200 and text.json()["language"] == "mr"
        assert "माटुंगा" not in text.json()["headline"] and "अंधेरी" in text.json()["headline"]
        svg = client.get(f"{base}/card.svg", params={"lang": "hi"})
        assert svg.headers["content-type"].startswith("image/svg+xml")
        audio = client.get(f"{base}/audio.wav", params={"lang": "en"})
        assert audio.status_code == 200 and audio.content[:4] == b"RIFF"
        assert client.get(f"{base}/text", params={"lang": "fr"}).status_code == 422
        assert client.get(f"{base}/text", params={"sequence": 9}).status_code == 404
        monkeypatch.setattr(
            main, "messages", lambda conn, a: [alert.model_copy(update={"is_test": False})]
        )
        assert client.get(f"{base}/text", params={"lang": "hi"}).status_code == 409
        langs = client.get("/v1/languages").json()["languages"]
        assert [x["code"] for x in langs] == ["en", "hi", "mr"]
    finally:
        main.app.dependency_overrides.clear()


def test_samples_cover_update_and_cancel():
    kinds = {(a.message_type, a.hazard) for a in render.samples()}
    assert (MessageType.UPDATE, Hazard.FLOOD) in kinds and (
        MessageType.CANCEL,
        Hazard.FLOOD,
    ) in kinds
    assert all(
        a.issued_at.tzinfo == UTC or a.issued_at.utcoffset() == timedelta(0)
        for a in render.samples()
    )


def test_guidance_gives_template_advice_and_ward_names_in_each_language():
    client = TestClient(main.app)
    for lang in render.LANGUAGES:
        g = client.get("/v1/guidance", params={"lang": lang}).json()
        t = render.templates(lang)
        assert g["advice"]["flood"]["red"] == t["actions"]["FLOOD_MOVE_UP"]["text"]
        assert g["advice"]["heat"]["orange"] == t["actions"]["HEAT_LIMIT_SUN"]["text"]
        assert "landslide" not in g["advice"]  # no landslide alert templates yet
        assert len(g["places"]) == 24 and g["places"]["K-W"]["label"] == render.place("K-W", lang)
        assert (g["unreviewed"] is None) == render.is_reviewed(lang)
    assert client.get("/v1/guidance", params={"lang": "fr"}).status_code == 422

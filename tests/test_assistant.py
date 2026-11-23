"""Stage 17: the assistant understands questions, answers from templates and the API, quotes
official guidance, and never answers outside what it covers."""

import tomllib
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from alerts import render
from api import main
from api.db import engine
from api.schemas import Hazard
from assistant import answer, retrieve, understand
from assistant import eval as evaluation

DEV = evaluation.questions("dev")


@pytest.mark.parametrize("q", DEV, ids=[q["q"] for q in DEV])
def test_dev_questions_are_understood(q):
    u = understand.understand(q["q"])  # language detected, as in the evaluation
    assert u.lang == q["lang"]
    assert u.intent == q["intent"]
    assert sorted(u.wards) == sorted(q.get("wards", []))
    if q["intent"] in ("risk", "advice", "clarify"):
        assert (u.hazard or None) == q.get("hazard")
    if q["intent"] in ("risk", "clarify"):
        assert u.day == q.get("day")


def test_marathi_case_endings_and_ward_ids():
    words = understand.tokens("उद्या कुर्ल्यात आणि वांद्र्यासाठी, बोरिवलीत")
    wards, names = understand.find_places(words)
    assert set(wards) == {"L", "H-E", "H-W", "R-C"}
    assert understand.find_ward_ids("What is the risk in ward K/E?") == ["K-E"]
    assert understand.find_ward_ids("के/पश्चिम वार्ड में") == ["K-W"]
    assert understand.find_ward_ids("ward A and ward T") == ["A", "T"]
    assert understand.find_ward_ids("सायन के पास") == []  # के is a postposition here


def test_longer_names_win_and_east_is_not_flood():
    u = understand.understand("क्या आज अंधेरी पूर्व में खतरा है?")
    assert u.wards == ["K-E"] and u.hazard is None  # पूर्व (east) is not पूर (flood)
    assert understand.understand("Flood risk in Andheri?").wards == ["K-E", "K-W"]


def test_language_detection():
    assert understand.detect_language("पुरानंतर नळाचे पाणी प्यावे का?") == "mr"
    assert understand.detect_language("कल बाढ़ आएगी क्या?") == "hi"
    assert understand.detect_language("Will it flood?") == "en"
    assert understand.understand("flood in kurla", lang="mr").lang == "en"


def test_templates_have_the_same_keys():
    def keys(lang):
        with open(answer.HERE / "templates" / f"{lang}.toml", "rb") as f:
            return set(render.leaves(tomllib.load(f)))

    assert keys("hi") == keys("en") == keys("mr")


def test_every_passage_has_a_source_page_and_text():
    found = retrieve.passages()
    assert len(found) > 200 and len({p.id for p in found}) == len(found)
    for p in found:
        assert p.text and p.page >= 1 and p.url.startswith("https://")
    langs = {(p.lang, p.hazard) for p in found}
    assert {("en", "flood"), ("hi", "flood"), ("mr", "heat"), ("en", "landslide")} <= langs


def fake_fetch(calls):
    risk = {
        "run": {"run_id": "flood-forecast-x", "is_test": True},
        "risks": [
            {
                "valid_from": "2026-11-22T18:30:00+00:00",
                "valid_to": "2026-11-23T18:30:00+00:00",
                "severity": "orange",
                "probability": 0.62,
                "trust": "low",
                "value": None,
            }
        ],
    }

    def fetch(path, params):
        calls.append((path, params))
        if path.endswith("/risk"):
            return risk
        if path.endswith("/impact"):
            ward = path.split("/")[3]
            route = {"status": "ok", "facility_name": "Ward School", "distance_m": 1234}
            return {"wards": [{"ward_id": ward, "shelter": route, "hospital": route}]}
        if path == "/v1/alerts":
            return {"alerts": []}
        if path == "/v1/official-alerts":
            return {"alerts": [], "last_fetch": None}
        return None

    return fetch


def test_risk_answer_comes_from_templates_and_the_api():
    calls = []
    now = datetime(2026, 11, 23, 6, 0, tzinfo=UTC)
    a = answer.answer("कल कुर्ला में जलभराव होगा क्या?", fake_fetch(calls), conn=None, now=now)
    assert calls == [("/v1/wards/L/risk", {"hazard": "flood"})]
    assert a.intent == "risk" and a.language == "hi" and a.runs == ["flood-forecast-x"]
    assert "कल के लिए अभी HazardLens पूर्वानुमान नहीं है" in a.text  # the run is for today
    assert "नारंगी (अधिक)" in a.text and "62%" in a.text
    assert render.templates("hi")["actions"]["FLOOD_AVOID_LOW_ROADS"]["text"] in a.text
    assert any("मतभेद" in n for n in a.notes)  # low trust
    today = answer.answer("Flood risk in Kurla today?", fake_fetch([]), conn=None, now=now)
    assert "no HazardLens forecast" not in today.text and "orange (high)" in today.text


def test_shelter_alerts_clarify_and_unknown():
    calls = []
    a = answer.answer("Nearest hospital from Malad", fake_fetch(calls), conn=None)
    assert a.intent == "shelter" and "Ward School, 1.2 km" in a.text and "shelter" not in a.text
    a = answer.answer("मुलुंडमध्ये कोणता अलर्ट आहे का?", fake_fetch(calls), conn=None)
    assert a.intent == "alerts" and "HazardLens इशारा लागू नाही" in a.text
    a = answer.answer("Will it flood tomorrow?", fake_fetch(calls), conn=None)
    assert a.intent == "clarify" and a.text == answer.templates("en")["other"]["clarify"]
    a = answer.answer("Who won the cricket match?", fake_fetch(calls), conn=None)
    assert a.intent == "unknown" and not a.quotes


def test_the_api_lets_the_assistant_read_only_four_routes():
    fetch = main.route_fetch(conn=None)
    with pytest.raises(ValueError):
        fetch("/v1/alerts/x/audio.wav", {})


def test_ask_rejects_bad_input():
    client = TestClient(main.app)
    main.app.dependency_overrides[main.get_conn] = lambda: None
    try:
        assert client.get("/v1/ask", params={"q": ""}).status_code == 422
        assert client.get("/v1/ask", params={"q": "x" * 501}).status_code == 422
        assert client.get("/v1/ask", params={"q": "flood", "lang": "fr"}).status_code == 422
    finally:
        main.app.dependency_overrides.clear()


def test_word_share_and_glossary():
    assert retrieve.word_share("drink water", "Drink sufficient water") == 1.0
    assert "सनस्ट्रोक" in retrieve.expand("उष्माघात झाल्यास काय करावे?")


@pytest.fixture
def db():
    try:
        with engine.connect() as conn:
            if not retrieve.ready(conn):
                pytest.skip("guidance not built: python -m assistant.retrieve --build")
            yield conn
    except OperationalError:
        pytest.skip("database not running")


def test_advice_quotes_guidance_word_for_word(db):
    a = answer.answer("पुरानंतर नळाचे पाणी प्यावे का?", fake_fetch([]), conn=db)
    assert a.intent == "advice" and a.language == "mr" and len(a.quotes) == 3
    texts = {p.text for p in retrieve.passages()}
    assert all(q.text in texts for q in a.quotes)
    assert "नळाचे पाणी" in a.text and any("imdagrimet.gov.in" in n for n in a.notes)


def test_landslide_advice_falls_back_to_english(db):
    a = answer.answer("दरड कोसळण्यापासून कसे वाचावे?", fake_fetch([]), conn=db)
    assert a.hazard == Hazard.LANDSLIDE and all(q.language == "en" for q in a.quotes)
    assert answer.templates("mr")["advice"]["fallback"] in a.text

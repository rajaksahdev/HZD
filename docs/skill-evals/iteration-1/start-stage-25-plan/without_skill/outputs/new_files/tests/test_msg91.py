"""Stage 25: real SMS through MSG91 for subscribers who opted in. No network: MSG91 is a fake
transport, and no database: routing is checked on subscriber rows in memory."""

import json
from datetime import UTC, datetime

import httpx
import pytest

from alerts import render
from api.db import Subscriber
from delivery import channels, msg91
from delivery.send import Service

NUMBER = "+919000000501"


def _sample(lang="en", index=0, test=True):
    alert = render.samples()[index].model_copy(update={"is_test": test})
    return alert, render.render(alert, lang)


def _registered(lang="en", index=0, test=True) -> msg91.Template:
    """The template a person would register for this kind of message (its draft)."""
    alert, text = _sample(lang, index, test)
    body = channels.sms_text(text, alert.is_test)
    return msg91.Template(lang, f"m91-{lang}-{index}", f"1107{index}", msg91.draft(text, body)[0])


class FakeMSG91:
    def __init__(self, status=200, answer=None, error=None):
        self.requests = []
        self.status, self.error = status, error
        self.answer = answer if answer is not None else {"type": "success", "message": "req-42"}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.error:
            raise self.error
        return httpx.Response(self.status, json=self.answer)

    def client(self):
        return httpx.Client(transport=httpx.MockTransport(self))


def _channel(fake, templates, key="secret-key"):
    return msg91.MSG91SMS(auth_key=key, templates=templates, client=fake.client())


@pytest.mark.parametrize("lang", render.LANGUAGES)
def test_template_matches_its_message_and_gives_the_variables(lang):
    alert, text = _sample(lang)
    body = channels.sms_text(text, alert.is_test)
    template = _registered(lang)
    assert template.text.count(msg91.VAR) == 3  # ward name, area, expiry
    values = template.fill(body)
    assert values is not None and all(len(v) <= msg91.VAR_MAX for v in values.values())
    rebuilt = template.text
    for v in values.values():  # MSG91 puts the values in, in order
        rebuilt = rebuilt.replace(msg91.VAR, v, 1)
    assert rebuilt == body
    # It covers every ward whose message has the same fixed text. (In Hindi and Marathi a long
    # ward name can push the emergency number out of 3 segments: that is another template.)
    for ward in render.wards()["areas"]:
        other = render.render(render.samples(ward)[0], lang)
        other_body = channels.sms_text(other, True)
        same = msg91.draft(other, other_body)[0] == template.text
        assert (template.fill(other_body) is not None) == same
    # It does not cover another kind of message.
    heat = channels.sms_text(_sample(lang, 2)[1], True)
    assert template.fill(heat) is None


def test_a_variable_holds_at_most_30_characters():
    t = msg91.Template("en", "m", "d", "Ward {#var#} now.")
    assert t.fill("Ward " + "x" * 30 + " now.") == {"var1": "x" * 30}
    assert t.fill("Ward " + "x" * 31 + " now.") is None


def test_sends_template_and_variables_never_the_number_in_the_log():
    fake = FakeMSG91()
    alert, text = _sample("mr")
    result = _channel(fake, [_registered("mr")]).send({"number": NUMBER}, alert, text, 3600)
    assert result.status == "sent"
    assert "req-42" in result.detail and "UCS-2" in result.detail and "11070" in result.detail
    (request,) = fake.requests
    assert str(request.url) == msg91.FLOW_URL
    assert request.headers["authkey"] == "secret-key"
    payload = json.loads(request.content)
    assert payload["template_id"] == "m91-mr-0"
    (recipient,) = payload["recipients"]
    assert recipient["mobiles"] == "919000000501"
    assert set(recipient) == {"mobiles", "var1", "var2", "var3"}
    assert "9000000501" not in f"{result.reason}{result.detail}"


def test_no_matching_template_means_no_request():
    fake = FakeMSG91()
    alert, text = _sample("en", index=2)  # heat; only a flood template registered
    result = _channel(fake, [_registered("en", 0)]).send({"number": NUMBER}, alert, text, 60)
    assert result.status == "failed" and "no registered DLT template" in result.reason
    assert fake.requests == []
    # Nor for the same message in another language.
    alert, text = _sample("hi")
    result = _channel(fake, [_registered("en", 0)]).send({"number": NUMBER}, alert, text, 60)
    assert result.status == "failed" and fake.requests == []


def test_no_auth_key_means_no_request():
    fake = FakeMSG91()
    alert, text = _sample()
    result = _channel(fake, [_registered()], key="").send({"number": NUMBER}, alert, text, 60)
    assert result.status == "failed" and "MSG91_AUTH_KEY" in result.reason
    assert fake.requests == []


@pytest.mark.parametrize(
    "fake, said",
    [
        (FakeMSG91(401, {"type": "error", "message": "Authentication failure"}), "HTTP 401"),
        (FakeMSG91(200, {"type": "error", "message": "Invalid mobile 919000000501"}), "Invalid"),
        (FakeMSG91(error=httpx.ConnectTimeout("timed out")), "not reached"),
    ],
)
def test_provider_errors_fail_for_a_retry_and_hide_the_number(fake, said):
    alert, text = _sample()
    result = _channel(fake, [_registered()]).send({"number": NUMBER}, alert, text, 60)
    assert result.status == "failed" and said in result.reason
    assert "9000000501" not in result.reason and not result.gone


def test_templates_file(tmp_path):
    assert msg91.load_templates(tmp_path / "none.toml") == []
    assert msg91.load_templates(msg91.TEMPLATES) == []  # the committed file: none registered
    path = tmp_path / "t.toml"
    path.write_text(
        '[[template]]\nlanguage = "en"\nmsg91_id = "a"\ndlt_id = "b"\ntext = "Hi {#var#}."\n',
        "utf-8",
    )
    (t,) = msg91.load_templates(path)
    assert t.fill("Hi K/West.") == {"var1": "K/West"}
    path.write_text('[[template]]\nlanguage = "en"\ntext = "x"\n', "utf-8")
    with pytest.raises(ValueError, match="msg91_id"):
        msg91.load_templates(path)


def test_provider_setting(monkeypatch):
    monkeypatch.delenv("SMS_PROVIDER", raising=False)
    assert msg91.from_env() is None
    monkeypatch.setenv("SMS_PROVIDER", "simulated")
    assert msg91.from_env() is None
    monkeypatch.setenv("SMS_PROVIDER", "MSG91")
    assert isinstance(msg91.from_env(), msg91.MSG91SMS)
    monkeypatch.setenv("SMS_PROVIDER", "twilio")
    with pytest.raises(ValueError):
        msg91.from_env()


def _sub(channel="sms", real=False):
    now = datetime.now(UTC)
    return Subscriber(
        id="s1",
        channel=channel,
        sealed="x",
        lookup="l",
        hint="h",
        wards="K-W",
        language="en",
        test=True,
        consent_at=now,
        created_at=now,
        active=True,
        real_sms_at=now if real else None,
    )


def test_only_subscribers_who_opted_in_get_real_sms(monkeypatch):
    monkeypatch.delenv("SMS_PROVIDER", raising=False)
    simulated, real, push = object(), msg91.MSG91SMS("k", []), object()
    service = Service(sms=simulated, push=push, cap=object(), contact_key=object(), real_sms=real)
    assert service.channel_for(_sub(real=True)) is real
    assert service.channel_for(_sub(real=False)) is simulated
    assert service.channel_for(_sub("webpush")) is push
    # Without a provider set up, even those who opted in stay simulated.
    off = Service(sms=simulated, push=push, cap=object(), contact_key=object())
    assert off.real_sms is None and off.channel_for(_sub(real=True)) is simulated


def test_coverage_lists_drafts_for_every_kind_of_message():
    cov = msg91.coverage([])
    assert all(r["covered"] == 0 and r["wards"] == 24 and r["drafts"] for r in cov.values())
    assert not any(r["long"] for r in cov.values())  # every variable fits DLT's 30 characters
    # Registering the drafts covers every ward's message.
    templates = [
        msg91.Template(kind.split()[0], f"m{i}", f"d{i}", d)
        for i, (kind, r) in enumerate(cov.items())
        for d in r["drafts"]
    ]
    assert all(r["covered"] == r["wards"] for r in msg91.coverage(templates).values())

"""Real SMS through MSG91 (Stage 25), for subscribers who opted in to real SMS.

Everyone else still goes to the simulated gateway (delivery/channels.py), and so does everyone
while SMS_PROVIDER is not "msg91". Real sending needs, in .env:

    SMS_PROVIDER=msg91
    MSG91_AUTH_KEY=...                       # MSG91 dashboard, API keys

and registered templates in delivery/msg91_templates.toml (or MSG91_TEMPLATES).

DLT: in India every commercial SMS must match a template registered on a DLT platform (TRAI
rules), where each {#var#} stands for at most 30 characters. MSG91 holds each DLT template as
one of its own templates, with ##var1##, ##var2##, ... in place of the {#var#}s, in order. Before
sending, this channel finds the registered template the text matches and sends its id with the
variable values, so MSG91 rebuilds exactly the text the simulated gateway would have written.
A text no registered template matches is not sent: the operator network would block it, and
the delivery log says why.

python -m delivery.msg91 --check     # which messages the registered templates cover
python -m delivery.msg91 --drafts    # template texts to register on DLT for what is not covered
"""

import argparse
import os
import re
import sys
import tomllib
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

import httpx

from api.config import ROOT
from api.schemas import Alert, AlertText, MessageType
from delivery.channels import Result, sms_encoding, sms_segments, sms_text

# Fixed, never from configuration: the auth key goes only to MSG91.
FLOW_URL = "https://control.msg91.com/api/v5/flow"
TEMPLATES = ROOT / "delivery" / "msg91_templates.toml"
VAR = "{#var#}"
VAR_MAX = 30  # DLT: characters one {#var#} may stand for


@dataclass(frozen=True)
class Template:
    language: str
    msg91_id: str  # the template id in MSG91, sent with each message
    dlt_id: str  # the DLT template id (MSG91 keeps it with its template; listed for people)
    text: str  # as registered on DLT, with {#var#} for each variable

    @cached_property
    def pattern(self) -> re.Pattern:
        literal = [re.escape(p) for p in self.text.split(VAR)]
        return re.compile(f"(.{{1,{VAR_MAX}}}?)".join(literal), re.DOTALL)

    def fill(self, body: str) -> dict[str, str] | None:
        """The variables that turn this template into `body`, or None if it does not match."""
        m = self.pattern.fullmatch(body)
        if m is None:
            return None
        return {f"var{i}": v for i, v in enumerate(m.groups(), start=1)}


def load_templates(path: Path | None = None) -> list[Template]:
    path = Path(path or os.getenv("MSG91_TEMPLATES") or TEMPLATES)
    if not path.exists():
        return []
    with open(path, "rb") as f:
        rows = tomllib.load(f).get("template", [])
    out = []
    for i, row in enumerate(rows, start=1):
        missing = [k for k in ("language", "msg91_id", "dlt_id", "text") if not row.get(k)]
        if missing:
            raise ValueError(f"{path.name}: template {i} has no {', '.join(missing)}")
        out.append(Template(**{k: str(row[k]).strip() for k in Template.__dataclass_fields__}))
    return out


def find(templates: list[Template], language: str, body: str):
    for t in templates:
        if t.language == language:
            values = t.fill(body)
            if values is not None:
                return t, values
    return None, None


class MSG91SMS:
    """Sends one SMS through MSG91's flow API. Never logs the number or the auth key."""

    name = "sms"

    def __init__(
        self,
        auth_key: str | None = None,
        templates: list[Template] | None = None,
        client: httpx.Client | None = None,
    ):
        self.auth_key = auth_key if auth_key is not None else os.getenv("MSG91_AUTH_KEY", "")
        self.templates = templates if templates is not None else load_templates()
        self.client = client or httpx.Client(timeout=15)

    def send(self, contact: dict, alert: Alert, text: AlertText, ttl: int) -> Result:
        if not self.auth_key:
            return Result("failed", "MSG91_AUTH_KEY not set")
        body = sms_text(text, alert.is_test)
        template, values = find(self.templates, text.language, body)
        if template is None:
            kind = f"{alert.message_type.value} {alert.hazard.value} {text.language}"
            if alert.message_type != MessageType.CANCEL:
                kind = f"{alert.severity.value} {kind}"
            return Result("failed", f"no registered DLT template matches this text ({kind})")
        number = contact["number"]  # +91 and 10 digits (delivery/subscribers.py)
        payload = {
            "template_id": template.msg91_id,
            "short_url": "0",
            "recipients": [{"mobiles": number.lstrip("+"), **values}],
        }
        try:
            resp = self.client.post(
                FLOW_URL,
                json=payload,
                headers={"authkey": self.auth_key, "accept": "application/json"},
            )
        except httpx.HTTPError as exc:  # network: retried on the next run
            return Result("failed", f"MSG91 not reached: {type(exc).__name__}"[:200])
        try:
            answer = resp.json()
        except ValueError:
            answer = {}
        said = _clean(str(answer.get("message", "")), number)
        if resp.status_code != 200 or answer.get("type") != "success":
            return Result("failed", f"MSG91 said HTTP {resp.status_code}: {said}"[:200])
        segments = f"{sms_segments(body)} {sms_encoding(body)} segment(s)"
        return Result("sent", detail=f"MSG91 request {said}, DLT {template.dlt_id}, {segments}")


def _clean(message: str, number: str) -> str:
    """A provider message fit for the log: one line, short, never the number."""
    message = message.replace(number, "•").replace(number.lstrip("+"), "•")
    return re.sub(r"\s+", " ", message).strip()[:120] or "no message"


def from_env() -> MSG91SMS | None:
    """The real SMS channel if SMS_PROVIDER=msg91, else None (everyone stays simulated)."""
    provider = os.getenv("SMS_PROVIDER", "simulated").strip().lower()
    if provider in ("", "simulated"):
        return None
    if provider != "msg91":
        raise ValueError(f"SMS_PROVIDER={provider!r}: use simulated or msg91")
    return MSG91SMS()


# --- Coverage and drafts ------------------------------------------------------------------------


def _messages():
    """Every kind of message the engine sends, TEST and live, for every ward and language,
    as SMS texts. A live message in a language not yet signed off is sent in English instead
    (delivery/send.py), so it needs no template of its own."""
    from alerts import render

    for ward in render.wards()["areas"]:
        for sample in render.samples(ward):
            for alert in (sample, sample.model_copy(update={"is_test": False})):
                for lang in render.LANGUAGES:
                    try:
                        text = render.render(alert, lang)
                    except render.UnreviewedLanguage:
                        continue
                    yield alert, text, sms_text(text, alert.is_test)


def _kind(alert: Alert, lang: str) -> str:
    level = "" if alert.message_type == MessageType.CANCEL else f" {alert.severity.value}"
    test = "TEST" if alert.is_test else "live"
    return f"{lang} {test} {alert.message_type.value} {alert.hazard.value}{level}"


def draft(text: AlertText, body: str) -> tuple[str, list[str]]:
    """The template text to register on DLT for `body`, and its variable values: the ward
    name, its area and the expiry are variables, everything else is fixed text."""
    from alerts import render

    values = []
    name, _, area = text.place.rpartition(" (")
    if area and text.place in body:
        body = body.replace(text.place, f"{VAR} ({VAR})")
        values += [name, area.removesuffix(")")]
    elif text.place in body:
        body = body.replace(text.place, VAR)
        values.append(text.place)
    if text.until and text.until in body:
        pattern = render.templates(text.language)["text"]["until"]
        before, after = pattern[: pattern.index("{")], pattern[pattern.rindex("}") + 1 :]
        when = text.until[len(before) : len(text.until) - len(after)]
        body = body.replace(text.until, before + VAR + after)
        values.append(when)
    return body, values


def coverage(templates: list[Template]) -> dict:
    """Per kind of message: in how many wards a registered template matches the text, drafts
    for the rest, and any variable longer than DLT allows."""
    out: dict = {}
    for alert, text, body in _messages():
        row = out.setdefault(
            _kind(alert, text.language), {"covered": 0, "wards": 0, "drafts": {}, "long": set()}
        )
        row["wards"] += 1
        if find(templates, text.language, body)[0] is not None:
            row["covered"] += 1
            continue
        d, values = draft(text, body)
        row["drafts"].setdefault(d, body)
        row["long"].update(v for v in values if len(v) > VAR_MAX)
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--drafts", action="store_true")
    parser.add_argument("--templates", type=Path)
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    templates = load_templates(args.templates)
    cov = coverage(templates)
    provider = os.getenv("SMS_PROVIDER") or "simulated"
    print(f"{len(templates)} registered template(s); SMS_PROVIDER={provider}")
    for kind, row in cov.items():
        print(f"  {kind:28} {row['covered']:2}/{row['wards']} wards covered")
        for value in sorted(row["long"]):
            print(f"      variable over {VAR_MAX} characters: {value} ({len(value)})")
        if args.drafts:
            for d in row["drafts"]:
                print(f"      draft: {d}")
    missing = sum(r["wards"] - r["covered"] for r in cov.values())
    if missing:
        print(f"{missing} ward messages have no template: they would not be sent by MSG91.")
    return 1 if args.check and missing else 0


if __name__ == "__main__":
    sys.exit(main())

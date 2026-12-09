"""The drill report (Stage 40): what happened to one drill alert, second by second.

For each message of the alert: when it was issued and by whom; each delivery channel; each
phone with check-ins for the ward (receipt and answer times after the message, its SMS
fallback); every text the gateway queued and sent; and the answers, including texts that could
not be linked to a subscriber. Device ids and numbers are shown masked. Written to
docs/drills/drill-<alert_id>.md.
"""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import median

from sqlalchemy import Connection, text

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "drills"
IST = timezone(timedelta(hours=5, minutes=30))


def _rows(conn: Connection, sql: str, **params) -> list[dict]:
    return [dict(r) for r in conn.execute(text(sql), params).mappings()]


def gather(conn: Connection, alert_id: str) -> dict:
    messages = _rows(
        conn,
        "SELECT sequence, message_type, severity, ward_id, hazard, issued_at, "
        "expires_at, approved_by, is_test, run_id FROM alert_messages WHERE "
        "alert_id = :a AND status = 'issued' ORDER BY sequence",
        a=alert_id,
    )
    if not messages:
        raise ValueError(f"no issued alert {alert_id}")
    first = messages[0]
    devices = _rows(
        conn,
        "SELECT device_id, created_at FROM app_devices WHERE active AND "
        ":w = ANY(string_to_array(wards, ',')) AND (test OR NOT :t) "
        "ORDER BY created_at",
        w=first["ward_id"],
        t=first["is_test"],
    )
    return {
        "alert_id": alert_id,
        "messages": messages,
        "deliveries": _rows(
            conn,
            "SELECT sequence, channel, subscriber_id, status, reason, "
            "sent_at FROM deliveries WHERE alert_id = :a ORDER BY sequence, "
            "channel, id",
            a=alert_id,
        ),
        "devices": devices,
        "receipts": _rows(
            conn,
            "SELECT sequence, device_id, received_at, via FROM "
            "delivery_receipts WHERE alert_id = :a",
            a=alert_id,
        ),
        "answers": _rows(
            conn,
            "SELECT id, status, source, device_id, hint, cell, received_at "
            "FROM alert_status WHERE alert_id = :a ORDER BY received_at",
            a=alert_id,
        ),
        "unlinked": _rows(
            conn,
            "SELECT id, status, hint, received_at FROM alert_status WHERE "
            "alert_id IS NULL AND received_at BETWEEN :s AND :e ORDER BY "
            "received_at",
            s=first["issued_at"],
            e=messages[-1]["expires_at"],
        ),
        "texts": _rows(
            conn,
            "SELECT id, purpose, sequence, hint, status, created_at, sent_at, "
            "detail FROM sms_outbox WHERE alert_id = :a ORDER BY id",
            a=alert_id,
        ),
    }


def _after(t: datetime | None, start: datetime) -> str:
    if t is None:
        return "—"
    s = (t - start).total_seconds()
    return f"+{s:.0f} s" if s < 120 else f"+{s / 60:.1f} min"


def _ist(t: datetime | None) -> str:
    return t.astimezone(IST).strftime("%d %b %H:%M:%S IST") if t else "—"


def _mask(device_id: str) -> str:
    return f"phone {device_id[:4]}…"


def markdown(d: dict) -> str:
    ms = d["messages"]
    first, issued = ms[0], {m["sequence"]: m["issued_at"] for m in ms}
    alert_seqs = [m["sequence"] for m in ms if m["message_type"] != "cancel"]
    lines = [
        f"# Drill {d['alert_id']}",
        "",
        f"{'TEST' if first['is_test'] else 'LIVE'} drill · ward {first['ward_id']} · "
        f"{first['hazard']} · started {_ist(first['issued_at'])} · run `{first['run_id']}`",
        "",
        "Written by `python -m drills report`. Phones are shown by the first characters of their "
        "device id, numbers masked.",
        "",
        "## Messages",
        "",
        "| # | Type | Level | Issued | Approved by |",
        "|---|---|---|---|---|",
    ]
    lines += [
        f"| {m['sequence']} | {m['message_type']} | {m['severity']} | "
        f"{_ist(m['issued_at'])} | {m['approved_by'] or 'sent by the rules'} |"
        for m in ms
    ]
    lines += [
        "",
        "## Delivery",
        "",
        "| # | Channel | Status | After the message | Reason |",
        "|---|---|---|---|---|",
    ]
    for x in d["deliveries"]:
        lines.append(
            f"| {x['sequence']} | {x['channel']} | {x['status']} | "
            f"{_after(x['sent_at'], issued[x['sequence']])} | {x['reason'] or ''} |"
        )
    lines += ["", "## Phones with check-ins", ""]
    if not d["devices"]:
        lines.append("No phone had check-ins on for this ward.")
    else:
        head = " | ".join(f"#{s} received" for s in alert_seqs)
        lines += [
            f"| Phone | {head} | Answer | Answered after |",
            "|---|" + "---|" * len(alert_seqs) + "---|---|",
        ]
        for dev in d["devices"]:
            got = {r["sequence"]: r for r in d["receipts"] if r["device_id"] == dev["device_id"]}
            cells = [
                f"{_after(got[s]['received_at'], issued[s])} ({got[s]['via']})"
                if s in got
                else "no"
                for s in alert_seqs
            ]
            ans = [a for a in d["answers"] if a["device_id"] == dev["device_id"]]
            last = ans[-1] if ans else None
            lines.append(
                f"| {_mask(dev['device_id'])} | " + " | ".join(cells) + f" | "
                f"{last['status'] if last else 'none'} | "
                f"{_after(last['received_at'], first['issued_at']) if last else '—'} |"
            )
    lines += ["", "## Texts through the gateway phone", ""]
    if not d["texts"]:
        lines.append("None.")
    else:
        lines += [
            "| Id | Purpose | Message | To | Status | Queued | Sent |",
            "|---|---|---|---|---|---|---|",
        ]
        for x in d["texts"]:
            start = issued.get(x["sequence"], first["issued_at"])
            lines.append(
                f"| {x['id']} | {x['purpose']} | {x['sequence'] or ''} | {x['hint']} | "
                f"{x['status']} | {_after(x['created_at'], start)} | "
                f"{_after(x['sent_at'], start)} |"
            )
    lines += ["", "## Answers", ""]
    latest: dict = {}
    for a in d["answers"]:
        latest[a["device_id"] or a["hint"]] = a
    safe = sum(a["status"] == "safe" for a in latest.values())
    help_ = sum(a["status"] == "help" for a in latest.values())
    lines.append(
        f"Safe {safe} · need help {help_} · from {len(latest)} people (latest answer "
        f"each); texts not linked to a subscriber in the drill window: "
        f"{len(d['unlinked'])}."
    )
    for a in d["answers"]:
        where = f", cell {a['cell']}" if a["cell"] else ""
        who = _mask(a["device_id"]) if a["device_id"] else a["hint"]
        lines.append(
            f"- {_after(a['received_at'], first['issued_at'])}: {a['status']} by "
            f"{a['source']} from {who}{where}"
        )
    delays = [
        (r["received_at"] - issued[r["sequence"]]).total_seconds()
        for r in d["receipts"]
        if r["sequence"] in issued
    ]
    lines += ["", "## Summary", ""]
    lines.append(
        f"- Receipts: {len(delays)}; median {median(delays):.0f} s after the message, "
        f"slowest {max(delays):.0f} s."
        if delays
        else "- Receipts: none."
    )
    fallbacks = [x for x in d["texts"] if x["purpose"] == "fallback"]
    lines.append(
        f"- SMS fallbacks: {len(fallbacks)} queued, "
        f"{sum(x['status'] == 'sent' for x in fallbacks)} sent by the gateway phone."
    )
    return "\n".join(lines) + "\n"


def write(conn: Connection, alert_id: str, out: Path = OUT) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"drill-{alert_id}.md"
    path.write_text(markdown(gather(conn, alert_id)), encoding="utf-8", newline="\n")
    return path

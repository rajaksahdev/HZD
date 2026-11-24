"""What the operator console shows (Stage 22), read straight from the database as at a time.

- waiting: drafts the engine held for an operator, with why.
- active: alerts in force, each with its delivery reach.
- reach: per alert, the subscribers who could get it (active now, following the ward,
  accepting TEST alerts if it is one; the delivery service picks them the same way) and how
  many a delivery reached, by channel; the CAP feed; the ward's population for scale. Reach
  counts subscribers, not people: nobody knows how many people saw a message.
- false alarms: the measured share per ward (Stage 13 targets) and, for recent alerts, what
  happened: confirmed by a validated flood report, cancelled by an operator as a false alarm,
  only 'no flooding' reports, or no outcome at all.
- log: the console's action log.
"""

from datetime import datetime, timedelta

from sqlalchemy import Connection, text

from alerts.engine import MIN_ALERT_DAYS

RECENT_DAYS = 14


def _rows(conn: Connection, sql: str, **params) -> list[dict]:
    return [dict(r) for r in conn.execute(text(sql), params).mappings()]


def waiting(conn: Connection, at: datetime) -> list[dict]:
    rows = _rows(
        conn,
        """
        SELECT m.id, m.alert_id, m.message_type, m.hazard, m.ward_id, m.severity, m.trust,
               m.action_code, m.onset, m.expires_at, m.reason, m.run_id, m.is_test,
               m.created_at, v.population,
               (SELECT i.severity FROM alert_messages i WHERE i.alert_id = m.alert_id
                  AND i.status = 'issued' AND i.issued_at <= :at
                  ORDER BY i.sequence DESC LIMIT 1) AS current_severity
        FROM alert_messages m LEFT JOIN ward_vulnerability v ON v.ward_id = m.ward_id
        WHERE m.status = 'pending' AND m.created_at <= :at AND m.expires_at > :at
        ORDER BY CASE m.severity WHEN 'red' THEN 0 ELSE 1 END, m.hazard, m.ward_id, m.id
        """,
        at=at,
    )
    for r in rows:
        r["reasons"] = [p for p in (r.pop("reason") or "").split("; ") if p]
    return rows


def active(conn: Connection, at: datetime) -> list[dict]:
    rows = _rows(
        conn,
        """
        SELECT * FROM (
          SELECT DISTINCT ON (m.alert_id) m.alert_id, m.sequence, m.message_type, m.hazard,
                 m.ward_id, m.severity, m.trust, m.action_code, m.onset, m.expires_at,
                 m.issued_at, m.is_test, m.approved_by, m.run_id
          FROM alert_messages m
          WHERE m.status = 'issued' AND m.issued_at <= :at
          ORDER BY m.alert_id, m.sequence DESC
        ) latest
        WHERE message_type <> 'cancel' AND expires_at > :at
        ORDER BY CASE severity WHEN 'red' THEN 0 ELSE 1 END, hazard, ward_id
        """,
        at=at,
    )
    found = reach(conn, [r["alert_id"] for r in rows], at)
    for r in rows:
        r["reach"] = found.get(r["alert_id"])
    return rows


def reach(conn: Connection, alert_ids: list[str], at: datetime) -> dict[str, dict]:
    """Per alert: subscribers who could get it and how many each channel reached."""
    if not alert_ids:
        return {}
    alerts = _rows(
        conn,
        """
        SELECT DISTINCT ON (m.alert_id) m.alert_id, m.ward_id, m.is_test, m.sequence,
               v.population
        FROM alert_messages m LEFT JOIN ward_vulnerability v ON v.ward_id = m.ward_id
        WHERE m.alert_id = ANY(:ids) AND m.status = 'issued' AND m.issued_at <= :at
        ORDER BY m.alert_id, m.sequence DESC
        """,
        ids=alert_ids,
        at=at,
    )
    following = _rows(
        conn,
        """
        SELECT s.id, s.channel, s.test, w.ward_id
        FROM subscribers s, unnest(string_to_array(s.wards, ',')) AS w(ward_id)
        WHERE s.active
        """,
    )
    logged = _rows(
        conn,
        """
        SELECT alert_id, channel, subscriber_id, status FROM deliveries
        WHERE alert_id = ANY(:ids) AND (sent_at IS NULL OR sent_at <= :at)
        """,
        ids=alert_ids,
        at=at,
    )
    out = {}
    for a in alerts:
        # Who could get it: active subscribers of the ward who accept this kind of alert, and
        # anyone a delivery was logged for (they may have unsubscribed since).
        could: dict[str, set] = {}
        for f in following:
            if f["ward_id"] == a["ward_id"] and (f["test"] or not a["is_test"]):
                could.setdefault(f["channel"], set()).add(f["id"])
        status: dict[str, dict[str, set]] = {}
        cap = False
        for d in logged:
            if d["alert_id"] != a["alert_id"]:
                continue
            if d["channel"] == "cap":
                cap = cap or d["status"] == "sent"
                continue
            could.setdefault(d["channel"], set()).add(d["subscriber_id"])
            by = status.setdefault(d["channel"], {})
            by.setdefault(d["status"], set()).add(d["subscriber_id"])
        channels = {}
        for channel, ids in could.items():
            by = status.get(channel, {})
            got = by.get("sent", set())
            channels[channel] = {
                "subscribers": len(ids),
                "reached": len(got),
                "failed": len(by.get("failed", set()) - got),
                "skipped": len(by.get("skipped", set()) - got),
            }
        subscribers = sum(c["subscribers"] for c in channels.values())
        reached = sum(c["reached"] for c in channels.values())
        out[a["alert_id"]] = {
            "ward_id": a["ward_id"],
            "population": a["population"],
            "cap_feed": cap,
            "subscribers": subscribers,
            "reached": reached,
            "share": None if subscribers == 0 else reached / subscribers,
            "channels": channels,
        }
    return out


def outcome(hazard: str, cancelled_by_operator: str | None, yes: int, no: int) -> str:
    """What happened to an alert, from the strongest evidence down."""
    if hazard == "flood" and yes:
        return "confirmed"
    if cancelled_by_operator:
        return "false alarm (operator)"
    if hazard != "flood":
        return "no outcome data"
    if no:
        return "not seen"
    return "no reports"


def false_alarms(conn: Connection, at: datetime, days: int = RECENT_DAYS) -> dict:
    wards = _rows(
        conn,
        """
        SELECT ward_id, hazard, alerts, confirmed, false_alarm, max_false_alarm, period
        FROM alert_targets WHERE hazard = 'flood' ORDER BY ward_id
        """,
    )
    for w in wards:
        w["judged"] = (w["alerts"] or 0) >= MIN_ALERT_DAYS and w["false_alarm"] is not None
        w["over"] = w["judged"] and w["false_alarm"] > w["max_false_alarm"]
    recent = _rows(
        conn,
        """
        WITH msgs AS (
          SELECT * FROM alert_messages
          WHERE status = 'issued' AND issued_at <= :at
        ), firsts AS (
          SELECT alert_id, min(issued_at) AS first_issued, max(sequence) AS last_seq,
                 max(CASE severity WHEN 'red' THEN 3 WHEN 'orange' THEN 2 ELSE 1 END) AS top
          FROM msgs GROUP BY alert_id
          HAVING min(issued_at) > :since
        )
        SELECT f.alert_id, f.first_issued, f.top, l.hazard, l.ward_id, l.message_type,
               l.issued_at AS last_issued, l.expires_at, l.is_test, l.onset,
               CASE WHEN l.message_type = 'cancel'
                     AND starts_with(l.reason, 'cancelled by operator')
                    THEN l.approved_by END AS cancelled_by,
               CASE WHEN l.message_type = 'cancel' THEN l.reason END AS cancel_reason
        FROM firsts f JOIN msgs l ON l.alert_id = f.alert_id AND l.sequence = f.last_seq
        ORDER BY f.first_issued DESC
        """,
        at=at,
        since=at - timedelta(days=days),
    )
    for r in recent:
        r["severity"] = {3: "red", 2: "orange"}.get(r.pop("top"), "yellow")
        start = r["onset"] or r["first_issued"]
        if r["message_type"] == "cancel":
            end, r["state"] = r["last_issued"], "cancelled"
        elif r["expires_at"] <= at:
            end, r["state"] = r["expires_at"], "expired"
        else:
            end, r["state"] = at, "active"
        counts = conn.execute(
            text(
                "SELECT count(*) FILTER (WHERE flooding AND status = 'validated') AS yes, "
                "count(*) FILTER (WHERE NOT flooding AND status = 'validated') AS no, "
                "count(*) FILTER (WHERE status = 'pending') AS unchecked "
                "FROM citizen_reports WHERE ward_id = :w AND is_test = :t "
                "AND observed_at BETWEEN :a AND :b"
            ),
            {"w": r["ward_id"], "t": r["is_test"], "a": start, "b": end},
        ).one()
        r["reports"] = {"flooding": counts.yes, "no_flooding": counts.no, "unchecked": counts[2]}
        r["outcome"] = outcome(r["hazard"], r["cancelled_by"], counts.yes, counts.no)
    ended = [r for r in recent if r["state"] != "active"]
    summary = {}
    for r in ended:
        summary[r["outcome"]] = summary.get(r["outcome"], 0) + 1
    return {
        "days": days,
        "wards": wards,
        "over_target": sum(w["over"] for w in wards),
        "recent": recent,
        "ended": len(ended),
        "by_outcome": summary,
    }


def action_log(conn: Connection, limit: int = 30) -> list[dict]:
    return _rows(
        conn,
        "SELECT at, acting_as, operator, action, target, ok, detail FROM operator_actions "
        "ORDER BY at DESC, id DESC LIMIT :n",
        n=limit,
    )

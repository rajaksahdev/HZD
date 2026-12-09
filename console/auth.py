"""Console logins (Stage 22): both factors to log in, a session cookie after that.

- The cookie holds a random token; the database keeps only its SHA-256.
- A session ends after 15 minutes without use, 8 hours after login, or on logout.
- Sending (approve, cancel) needs both factors given in the last 5 minutes: the login counts;
  after that the operator types a fresh authenticator code, which works once like any other.
- Every login, refused or not, is in the action log (console/views.py reads it back).
"""

import hashlib
import secrets
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from alerts import operators
from api.db import Operator, OperatorAction, OperatorSession

IDLE = timedelta(minutes=15)
MAX_AGE = timedelta(hours=8)
FRESH = timedelta(minutes=5)
COOKIE = "hzd_console"


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def log(
    session: Session,
    now: datetime,
    operator: str | None,
    action: str,
    ok: bool,
    target: str | None = None,
    detail: str | None = None,
    acting_as: datetime | None = None,
) -> None:
    session.add(
        OperatorAction(
            at=now,
            acting_as=acting_as,
            operator=operator,
            action=action,
            target=target,
            ok=ok,
            detail=(detail or None) and detail[:300],
        )
    )


def start(session: Session, name: str, password: str, code: str, now: datetime) -> str:
    """Check both factors and open a session; return the cookie token. The caller commits even
    when this raises, so that failures are counted and logged."""
    try:
        if name == operators.DRILL_OPERATOR:  # Stage 40: an automatic account, never a person
            raise operators.LoginError("the drill operator cannot use the console")
        op = operators.login(session, name, password, code, now)
    except operators.LoginError as exc:
        log(session, now, name[:64], "login", False, detail=str(exc))
        raise
    token = secrets.token_urlsafe(32)
    session.add(
        OperatorSession(
            token_hash=_hash(token),
            operator=op.name,
            created_at=now,
            last_seen=now,
            verified_at=now,
        )
    )
    log(session, now, op.name, "login", True)
    return token


def find(session: Session, token: str | None, now: datetime) -> OperatorSession | None:
    """The live session for a cookie, or None. Touching it keeps it alive."""
    if not token:
        return None
    row = session.get(OperatorSession, _hash(token), with_for_update=True)
    if row is None or row.ended_at is not None:
        return None
    if now - row.last_seen > IDLE or now - row.created_at > MAX_AGE:
        row.ended_at = now
        return None
    op = session.get(Operator, row.operator)
    if op is None or not op.active:
        row.ended_at = now
        return None
    row.last_seen = now
    return row


def fresh(row: OperatorSession, now: datetime) -> bool:
    return now - row.verified_at <= FRESH


def step_up(session: Session, row: OperatorSession, code: str | None, now: datetime) -> None:
    """Make sure both factors are recent before a send: a fresh code if the last is too old."""
    if fresh(row, now) and not code:
        return
    if not code:
        raise operators.LoginError("type a fresh authenticator code to send")
    try:
        operators.confirm(session, row.operator, code, now)
    except operators.LoginError as exc:
        log(session, now, row.operator, "confirm", False, detail=str(exc))
        raise
    row.verified_at = now


def end(session: Session, row: OperatorSession, now: datetime) -> None:
    row.ended_at = now
    log(session, now, row.operator, "logout", True)

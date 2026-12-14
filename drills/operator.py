"""The automatic drill operator (Stage 40; decision 1 of 2026-12-01).

Drills go through the same approval as everything else: a held draft, sent only by
alerts.engine.approve_as after operators.login has checked a password and a TOTP code. For a
drill the operator is an account, `drill-operator`, whose password and TOTP secret are generated
here and kept in secrets/drill_operator.json (never in the repository, never printed). It can
act on TEST drill messages only (alerts/engine.py drill_guard) and cannot log in to the console.

Codes follow the same rules as a person's: each works once, within one 30 s step either side. A
drill that approves and updates within the same step uses the next step's code, as an operator
whose phone clock runs a little ahead would.
"""

import json
import os
import secrets
from datetime import datetime
from pathlib import Path

from sqlalchemy.orm import Session

from alerts import operators
from api.db import Operator
from delivery.keys import SECRETS

NAME = operators.DRILL_OPERATOR
PATH = SECRETS / "drill_operator.json"


def ensure(session: Session, now: datetime, path: Path | None = None) -> dict:
    """The drill operator's credentials, creating (or re-keying) the account when needed."""
    path = path or PATH
    op = session.get(Operator, NAME)
    if op is not None and op.active and path.exists():
        creds = json.loads(path.read_text(encoding="utf-8"))
        if creds.get("totp_secret") == op.totp_secret and operators.check_password(
            creds.get("password", ""), op.password_hash
        ):
            return creds
    password = secrets.token_urlsafe(24)
    if op is None:
        secret = operators.add(session, NAME, password, now)
    else:  # file lost or stale, or the account switched off: new factors, old ones dead
        secret = operators.new_secret()
        op.password_hash, op.totp_secret = operators.hash_password(password), secret
        op.active, op.failures, op.locked_until, op.last_step = True, 0, None, 0
    session.flush()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"name": NAME, "password": password, "totp_secret": secret}), encoding="utf-8"
    )
    if os.name != "nt":
        path.chmod(0o600)
    return {"name": NAME, "password": password, "totp_secret": secret}


def ready_at(session: Session, now: datetime) -> datetime:
    """When the drill operator can next sign in: now, or the start of the first 30 s step whose
    code (or the next one, within the drift) has not been used. Codes are used once, so a run
    that acts twice within seconds waits for the next step, as a person would."""
    op = session.get(Operator, NAME)
    last = op.last_step if op is not None else 0
    first = last - operators.DRIFT + 1  # the first step at which step or step + DRIFT is unused
    if operators.step_of(now) >= first:
        return now
    return datetime.fromtimestamp(first * operators.STEP, tz=now.tzinfo)


def login(session: Session, creds: dict, now: datetime) -> Operator:
    """Both factors through operators.login, like any operator. Raises LoginError."""
    op = session.get(Operator, NAME)
    now_step, last = operators.step_of(now), op.last_step if op is not None else 0
    # The code of this step, or of the next one if this one is spent (within the drift allowed).
    step = next((s for s in (now_step, now_step + operators.DRIFT) if s > last), None)
    if step is None:
        raise operators.LoginError("the drill operator's codes for now are used: wait 30 s")
    code = operators.code_at(creds["totp_secret"], step)
    return operators.login(session, NAME, creds["password"], code, now)

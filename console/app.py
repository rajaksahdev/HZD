"""Operator console (Stage 22): active alerts, approvals, delivery reach and false alarms.

It runs beside the alert engine, on the machine that holds the signing key, and listens on
127.0.0.1 only. The public API (api/main.py) never signs anything and never sees this page.

    python -m console                       http://127.0.0.1:8020
    python -m console --at 2025-08-19T07:00+05:30    act as at that time (a hindcast drill)

Operators log in with a password and an authenticator code (python -m alerts.operators --add).
Approving or cancelling needs both factors from the last 5 minutes, or a fresh code. After a
send the delivery service runs for that alert, so its reach shows at once.

With --at the console acts as at that time and lets it run on: drafts and alerts are those of
that moment, and what is approved or cancelled is issued then. Logins and sessions always use
the real clock.
"""

import argparse
import logging
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import Cookie, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from alerts import engine, keys, operators
from api.db import AlertMessage, SessionLocal, init_db
from api.db import engine as db_engine
from console import auth, views

STATIC = Path(__file__).resolve().parent / "static"
PORT = 8020
HOSTS = ["127.0.0.1", "localhost"]
HEADER = "x-hazardlens-console"  # a cross-site form cannot set it, so POSTs need it
log = logging.getLogger("console")


class Clock:
    """Wall time for logins; acting time for alerts (wall time unless --at was given)."""

    def __init__(self, at: datetime | None = None, wall: Callable[[], datetime] | None = None):
        self._wall = wall or (lambda: datetime.now(UTC))
        self.simulated = at is not None
        self._offset = (at - self._wall()) if at is not None else None

    def wall(self) -> datetime:
        return self._wall()

    def acting(self) -> datetime:
        now = self._wall()
        return now + self._offset if self._offset is not None else now


def deliver_now(alert_id: str, at: datetime) -> dict:
    """Run the delivery service for one alert (Stage 18). It reads the contact and VAPID keys
    in secrets/, which live on this machine too."""
    from delivery.send import Service

    counts = Service().run(at, alert_id)
    return {f"{channel} {status}": n for (channel, status), n in sorted(counts.items())}


class Login(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=200)
    code: str = Field(min_length=6, max_length=8)


class Approve(BaseModel):
    message_ids: list[int] = Field(min_length=1, max_length=50)
    code: str | None = Field(None, max_length=8)


class Reject(BaseModel):
    message_ids: list[int] = Field(min_length=1, max_length=50)
    reason: str = Field(min_length=3, max_length=200)


class Reveal(BaseModel):
    status_id: int
    code: str = Field(min_length=6, max_length=8)  # always a fresh code, however recent the login


class Cancel(BaseModel):
    alert_id: str = Field(min_length=1, max_length=40)
    reason: str = Field(min_length=3, max_length=200)
    code: str | None = Field(None, max_length=8)


def create_app(
    clock: Clock | None = None,
    private: Ed25519PrivateKey | None = None,
    deliver: Callable[[str, datetime], dict] | None = deliver_now,
    hosts: list[str] | None = None,
) -> FastAPI:
    clock = clock or Clock()
    init_db()
    private = private or keys.load()
    keys.register(private)
    app = FastAPI(title="HazardLens operator console", docs_url=None, redoc_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=hosts or HOSTS)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if request.method not in ("GET", "HEAD") and request.headers.get(HEADER) != "1":
            return JSONResponse({"detail": "missing console header"}, status_code=403)
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'"
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        return response

    def acting_as():
        return clock.acting() if clock.simulated else None

    def clock_info() -> dict:
        return {
            "acting": clock.acting(),
            "simulated": clock.simulated,
            "live": engine.live(),
        }

    def operator_of(session, token):
        row = auth.find(session, token, clock.wall())
        if row is None:
            session.commit()  # keep a timed-out session ended
            raise HTTPException(401, "log in first")
        return row

    def stepped_up(session, row, code):
        try:
            auth.step_up(session, row, code, clock.wall())
        except operators.LoginError as exc:
            session.commit()  # count the failure and keep the log
            raise HTTPException(403, str(exc)) from exc

    Token = Annotated[str | None, Cookie(alias=auth.COOKIE)]

    @app.get("/")
    def page():
        return FileResponse(STATIC / "index.html")

    @app.post("/api/login")
    def login(body: Login, request: Request, response: Response):
        now = clock.wall()
        with SessionLocal() as session:
            try:
                token = auth.start(session, body.name, body.password, body.code, now)
            except operators.LoginError as exc:
                session.commit()
                raise HTTPException(401, str(exc)) from exc
            session.commit()
        response.set_cookie(
            auth.COOKIE,
            token,
            max_age=int(auth.MAX_AGE.total_seconds()),
            httponly=True,
            samesite="strict",
            secure=request.url.scheme == "https",
            path="/",
        )
        return {"operator": body.name, "clock": clock_info()}

    @app.post("/api/logout")
    def logout(response: Response, token: Token = None):
        with SessionLocal() as session:
            row = auth.find(session, token, clock.wall())
            if row is not None:
                auth.end(session, row, clock.wall())
            session.commit()
        response.delete_cookie(auth.COOKIE, path="/")
        return {"ok": True}

    @app.get("/api/me")
    def me(token: Token = None):
        now = clock.wall()
        with SessionLocal() as session:
            row = operator_of(session, token)
            out = {
                "operator": row.operator,
                "fresh_until": row.verified_at + auth.FRESH,
                "idle_minutes": int(auth.IDLE.total_seconds() // 60),
                "now": now,
                "clock": clock_info(),
            }
            session.commit()
        return out

    @app.get("/api/overview")
    def overview(token: Token = None):
        with SessionLocal() as session:
            row = operator_of(session, token)
            fresh_until = row.verified_at + auth.FRESH
            session.commit()
        at = clock.acting()
        with db_engine.connect() as conn:
            return {
                "operator": row.operator,
                "fresh_until": fresh_until,
                "now": clock.wall(),
                "clock": clock_info(),
                "waiting": views.waiting(conn, at),
                "active": views.active(conn, at),
                "false_alarms": views.false_alarms(conn, at),
                "help": views.help_requests(conn, at),
                "log": views.action_log(conn),
            }

    @app.get("/api/alerts/{alert_id}")
    def alert_detail(alert_id: str, token: Token = None):
        with SessionLocal() as session:
            operator_of(session, token)
            session.commit()
        at = clock.acting()
        with db_engine.connect() as conn:
            history = [
                m.model_dump(mode="json")
                for m in engine.messages(conn, alert_id)
                if m.issued_at <= at
            ]
            if not history:
                raise HTTPException(404, f"no alert {alert_id}")
            deliveries = views._rows(
                conn,
                "SELECT sequence, message_type, channel, subscriber_id, language, status, "
                "reason, attempts, sent_at FROM deliveries WHERE alert_id = :a "
                "ORDER BY sequence, channel, id",
                a=alert_id,
            )
            return {
                "alert_id": alert_id,
                "messages": history,
                "reach": views.reach(conn, [alert_id], at).get(alert_id),
                "checkins": views.checkins(conn, [alert_id], at).get(alert_id),
                "help": views.help_requests(conn, at, alert_id, hours=24 * 30),
                "deliveries": deliveries,
            }

    def _deliver(alert_ids: list[str], at: datetime) -> dict:
        out = {}
        for alert_id in dict.fromkeys(alert_ids):
            if deliver is None:
                out[alert_id] = {"note": "delivery runs separately"}
                continue
            try:
                out[alert_id] = deliver(alert_id, at)
            except Exception as exc:  # delivery must never undo a send; it retries later
                log.exception("delivery for %s failed", alert_id)
                out[alert_id] = {"error": f"delivery failed ({type(exc).__name__}); it retries"}
        return out

    @app.post("/api/approve")
    def approve(body: Approve, token: Token = None):
        now, at = clock.wall(), clock.acting()
        results, sent = [], []
        with SessionLocal() as session:
            row = operator_of(session, token)
            stepped_up(session, row, body.code)
            for mid in dict.fromkeys(body.message_ids):
                try:
                    draft = session.get(AlertMessage, mid)
                    if draft is not None and draft.created_at > at:  # a drill clock before it
                        raise ValueError(f"message {mid} did not exist yet at {at:%d %b %H:%M} UTC")
                    alert = engine.approve_as(session, mid, row.operator, at, private)
                except ValueError as exc:
                    auth.log(session, now, row.operator, "approve", False, str(mid), str(exc),
                             acting_as())  # fmt: skip
                    results.append({"message_id": mid, "ok": False, "error": str(exc)})
                    continue
                detail = f"{alert.message_type.value} {alert.alert_id} #{alert.sequence}"
                auth.log(session, now, row.operator, "approve", True, str(mid), detail, acting_as())
                results.append(
                    {
                        "message_id": mid,
                        "ok": True,
                        "alert_id": alert.alert_id,
                        "sequence": alert.sequence,
                        "message_type": alert.message_type.value,
                    }
                )
                sent.append(alert.alert_id)
            session.commit()
        return {"results": results, "delivery": _deliver(sent, at)}

    @app.post("/api/reject")
    def reject(body: Reject, token: Token = None):
        now, at = clock.wall(), clock.acting()
        results = []
        with SessionLocal() as session:
            row = operator_of(session, token)
            for mid in dict.fromkeys(body.message_ids):
                try:
                    engine.reject_as(session, mid, row.operator, body.reason, at)
                except ValueError as exc:
                    auth.log(session, now, row.operator, "reject", False, str(mid), str(exc),
                             acting_as())  # fmt: skip
                    results.append({"message_id": mid, "ok": False, "error": str(exc)})
                    continue
                auth.log(session, now, row.operator, "reject", True, str(mid), body.reason,
                         acting_as())  # fmt: skip
                results.append({"message_id": mid, "ok": True})
            session.commit()
        return {"results": results}

    @app.post("/api/cancel")
    def cancel(body: Cancel, token: Token = None):
        now, at = clock.wall(), clock.acting()
        with SessionLocal() as session:
            row = operator_of(session, token)
            stepped_up(session, row, body.code)
            try:
                alert = engine.cancel_as(
                    session, body.alert_id, row.operator, body.reason, at, private
                )
            except ValueError as exc:
                auth.log(session, now, row.operator, "cancel", False, body.alert_id, str(exc),
                         acting_as())  # fmt: skip
                session.commit()
                raise HTTPException(409, str(exc)) from exc
            auth.log(
                session,
                now,
                row.operator,
                "cancel",
                True,
                body.alert_id,
                f"#{alert.sequence}: {body.reason}",
                acting_as(),
            )
            session.commit()
        return {
            "alert_id": alert.alert_id,
            "sequence": alert.sequence,
            "delivery": _deliver([alert.alert_id], at),
        }

    @app.post("/api/reveal")
    def reveal(body: Reveal, token: Token = None):
        """Stage 40: the full number behind one call for help, to call the person back. Needs a
        fresh authenticator code every time, and every reveal (refused ones too) is logged."""
        from sqlalchemy import text

        from delivery import keys as delivery_keys
        from delivery import seal

        now = clock.wall()
        with SessionLocal() as session:
            row = operator_of(session, token)
            try:
                operators.confirm(session, row.operator, body.code, now)
            except operators.LoginError as exc:
                auth.log(session, now, row.operator, "reveal", False, str(body.status_id), str(exc))
                session.commit()
                raise HTTPException(403, str(exc)) from exc
            row.verified_at = now
            found = session.execute(
                text("SELECT sealed, hint, status FROM alert_status WHERE id = :i"),
                {"i": body.status_id},
            ).first()  # fmt: skip
            if found is None or not found.sealed or found.status != "help":
                auth.log(session, now, row.operator, "reveal", False, str(body.status_id),
                         "no number for this answer")  # fmt: skip
                session.commit()
                raise HTTPException(404, "no number for this answer")
            number = seal.open_sealed(delivery_keys.load_contact(), found.sealed)["number"]
            auth.log(session, now, row.operator, "reveal", True, str(body.status_id), found.hint)
            session.commit()
        return {"status_id": body.status_id, "number": number}

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument(
        "--at",
        type=lambda s: datetime.fromisoformat(s).astimezone(UTC),
        help="act as at this time and let it run on (ISO, e.g. 2025-08-19T07:00+05:30)",
    )
    args = parser.parse_args(argv)
    import uvicorn

    app = create_app(Clock(args.at))
    print(f"Operator console on http://127.0.0.1:{args.port}  (this machine only)")
    uvicorn.run(app, host="127.0.0.1", port=args.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""The SMS bridge (Stage 40): where the gateway phone takes texts to send and hands in texts it
received. It runs on the PC beside the delivery service, because it opens sealed numbers with
the contact key in secrets/ (the public API never does), and listens on 127.0.0.1 only: the
gateway phone reaches it over USB (adb reverse tcp:8030 tcp:8030), not over the network.

Every request must be signed with the shared gateway key (delivery/gateway.py).

    POST /gateway/outbox   {"max": 5}                      -> texts to send now (claimed)
    POST /gateway/sent     {"id": 7, "ok": true, "detail": "..."}
    POST /gateway/inbound  {"from": "+91...", "body": "SAFE", "received_at": "ISO time"}
    GET  /gateway/ping                                      -> queued count (signed too)

A text claimed but not reported within 10 minutes goes back to the queue (the phone may have
lost it); the phone sends each claimed id once and reports it, so a text is sent at most twice
in the worst case. Inbound texts are stored once (status/sms.py).

python -m delivery.sms_bridge            http://127.0.0.1:8030 (needs SMS_CHANNEL=gateway to fill)
"""

import argparse
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import text
from starlette.middleware.trustedhost import TrustedHostMiddleware

from api.db import SessionLocal, init_db
from delivery import gateway, keys, seal

PORT = 8030
RECLAIM = timedelta(minutes=10)
HOSTS = ["127.0.0.1", "localhost"]


class Take(BaseModel):
    max: int = Field(5, ge=1, le=20)


class Sent(BaseModel):
    id: int
    ok: bool
    detail: str | None = Field(None, max_length=200)


class Inbound(BaseModel):
    from_: str = Field(alias="from", min_length=3, max_length=20)
    body: str = Field(min_length=1, max_length=1600)
    received_at: datetime


def create_app(
    key: bytes | None = None,
    contact_key=None,
    clock: Callable[[], float] = time.time,
    hosts: list[str] | None = None,
) -> FastAPI:
    init_db()
    key = key or gateway.load()
    if key is None:
        raise SystemExit("No gateway key: python -m delivery.gateway --new-key")
    contact_key = contact_key or keys.load_contact()
    public = seal.public_b64(contact_key)
    app = FastAPI(title="HazardLens SMS bridge", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=hosts or HOSTS)

    @app.middleware("http")
    async def signed(request: Request, call_next):
        body = await request.body()
        why = gateway.verify(
            key,
            request.method,
            request.url.path,
            request.headers.get(gateway.TIME_HEADER),
            request.headers.get(gateway.SIGN_HEADER),
            body,
            int(clock()),
        )
        if why:
            return JSONResponse({"detail": f"refused: {why}"}, status_code=401)
        return await call_next(request)

    def now() -> datetime:
        return datetime.fromtimestamp(clock(), UTC)

    @app.get("/gateway/ping")
    def ping():
        with SessionLocal() as session:
            n = session.execute(
                text("SELECT count(*) FROM sms_outbox WHERE status = 'queued'")
            ).scalar()
        return {"ok": True, "queued": n, "time": now()}

    @app.post("/gateway/outbox")
    def outbox(body: Take):
        t = now()
        with SessionLocal.begin() as session:
            session.execute(
                text(
                    "UPDATE sms_outbox SET status = 'queued', claimed_at = NULL "
                    "WHERE status = 'claimed' AND claimed_at < :t"
                ),
                {"t": t - RECLAIM},
            )
            rows = (
                session.execute(
                    text(
                        "UPDATE sms_outbox SET status = 'claimed', claimed_at = :t WHERE id IN ("
                        "SELECT id FROM sms_outbox WHERE status = 'queued' ORDER BY created_at, id "
                        "LIMIT :m FOR UPDATE SKIP LOCKED) RETURNING id, sealed, body, purpose"
                    ),
                    {"t": t, "m": body.max},
                )
                .mappings()
                .all()
            )
            texts = [
                {
                    "id": r["id"],
                    "to": seal.open_sealed(contact_key, r["sealed"])["number"],
                    "body": r["body"],
                    "purpose": r["purpose"],
                }
                for r in sorted(rows, key=lambda r: r["id"])
            ]
        return {"texts": texts}

    @app.post("/gateway/sent")
    def sent(body: Sent):
        with SessionLocal.begin() as session:
            done = session.execute(
                text(
                    "UPDATE sms_outbox SET status = :s, sent_at = CASE WHEN :ok THEN :t END, "
                    "detail = :d WHERE id = :i AND status = 'claimed'"
                ),
                {
                    "s": "sent" if body.ok else "failed",
                    "ok": body.ok,
                    "t": now(),
                    "d": body.detail,
                    "i": body.id,
                },
            )
        if done.rowcount != 1:
            raise HTTPException(409, f"text {body.id} is not waiting for a report")
        return {"ok": True}

    @app.post("/gateway/inbound")
    def inbound(body: Inbound):
        from status import sms

        with SessionLocal.begin() as session:
            out = sms.receive(
                session, body.from_, body.body, body.received_at, public, keys.pepper(), now()
            )
        return {k: v for k, v in out.items() if k != "subscriber"}

    return app


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--port", type=int, default=PORT)
    args = parser.parse_args(argv)
    import uvicorn

    app = create_app()
    print(
        f"SMS bridge on http://127.0.0.1:{args.port} (gateway phone over USB: "
        f"adb reverse tcp:{args.port} tcp:{args.port})"
    )
    uvicorn.run(app, host="127.0.0.1", port=args.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())

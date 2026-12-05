"""The replay database (Stage 29a): a separate Postgres database on the same server.

Replays read the live database inside READ ONLY transactions and write only here, so a replay
can never change live tables. The database is created on first use; its schema is the SQL in
replay/migrations/, applied once each (recorded in its own schema_migrations).
"""

from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from api.config import settings

MIGRATIONS = Path(__file__).parent / "migrations"


def replay_url() -> str:
    url = settings.replay_database_url
    if make_url(url).database == make_url(settings.database_url).database:
        raise RuntimeError("REPLAY_DATABASE_URL must name a database other than the live one")
    return url


@lru_cache(maxsize=1)
def engine():
    return create_engine(replay_url(), pool_pre_ping=True)


def live_engine():
    from api.db import engine as live

    return live


@contextmanager
def read_live():
    """A connection to the live database that cannot write."""
    with live_engine().connect() as conn:
        conn.execute(text("SET TRANSACTION READ ONLY"))
        try:
            yield conn
        finally:
            conn.rollback()


def ensure_database() -> bool:
    """Create the replay database if it does not exist. Returns True when it was created."""
    name = make_url(replay_url()).database
    with live_engine().connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        exists = conn.execute(
            text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": name}
        ).scalar()
        if not exists:
            conn.execute(text(f'CREATE DATABASE "{name}"'))
    return not exists


def init() -> list[str]:
    """Create the database if needed and apply new migrations. Returns those applied."""
    ensure_database()
    applied = []
    with engine().begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(29)"))
        conn.execute(
            text(
                "CREATE TABLE IF NOT EXISTS schema_migrations "
                "(name varchar(128) PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
            )
        )
        done = {r[0] for r in conn.execute(text("SELECT name FROM schema_migrations"))}
        for path in sorted(MIGRATIONS.glob("*.sql")):
            if path.name not in done:
                conn.exec_driver_sql(path.read_text(encoding="utf-8"))
                conn.execute(
                    text("INSERT INTO schema_migrations (name) VALUES (:n)"), {"n": path.name}
                )
                applied.append(path.name)
    return applied

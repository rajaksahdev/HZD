"""Ed25519 signing key for evacuation route packs (Stage 35), separate from the alert key.

Accepted on 2026-12-01: route packs are signed with their own key, never the alert key. Phones
ship both public keys and reject a pack signed with the alert key and an alert signed with the
pack key. So:
- the pack key lives in its own file (PACK_SIGNING_KEY_PATH, default secrets/pack_key.pem,
  never committed), and its public half in its own table, pack_keys (never alert_keys);
- its key_id starts with "hzp-" (alert keys: "hzd-"), so the two can never be confused;
- it refuses to be made at, or loaded from, the alert key's path, or to be the same key.

The public API never opens the private file: it serves pack files that are already signed, and
the public keys from pack_keys. Signing uses the same canonical JSON as alerts (alerts.keys).

python -m alerts.pack_keys --new      make the pack key (refuses to overwrite) and register it
python -m alerts.pack_keys --show     key_id and public key of the current file
"""

import argparse
import base64
import hashlib
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import text

from alerts import keys
from api.config import ROOT

DEFAULT_PATH = ROOT / "secrets" / "pack_key.pem"
PREFIX = "hzp-"


def key_path() -> Path:
    value = os.getenv("PACK_SIGNING_KEY_PATH")
    if not value:
        return DEFAULT_PATH
    path = Path(value)
    return path if path.is_absolute() else ROOT / path


def key_id(public_raw: bytes) -> str:
    """hzp- and the first 8 bytes of the public key's SHA-256 (alert keys use hzd-)."""
    return PREFIX + hashlib.sha256(public_raw).hexdigest()[:16]


def _not_the_alert_key(path: Path, private: Ed25519PrivateKey | None = None) -> None:
    alert_path = keys.key_path()
    if path.resolve() == alert_path.resolve():
        raise ValueError("the pack key must not be the alert key file")
    if private is not None and alert_path.exists():
        if keys.public_raw(keys.load(alert_path)) == keys.public_raw(private):
            raise ValueError(f"{path} holds the alert key; route packs need their own key")


def generate(path: Path | None = None) -> Ed25519PrivateKey:
    path = path or key_path()
    _not_the_alert_key(path)
    private = keys.generate(path)
    _not_the_alert_key(path, private)
    return private


def load(path: Path | None = None) -> Ed25519PrivateKey:
    path = path or key_path()
    _not_the_alert_key(path)
    if not path.exists():
        raise FileNotFoundError(f"no pack key at {path}. Run: python -m alerts.pack_keys --new")
    private = keys.load(path)
    _not_the_alert_key(path, private)
    return private


def register(private: Ed25519PrivateKey) -> str:
    """Store the public half in pack_keys (once) and return its key_id."""
    from api.db import engine, init_db

    raw = keys.public_raw(private)
    kid = key_id(raw)
    init_db()
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO pack_keys (key_id, public_key, created_at) VALUES (:k, :p, :t) "
                "ON CONFLICT (key_id) DO NOTHING"
            ),
            {"k": kid, "p": base64.b64encode(raw).decode(), "t": datetime.now(UTC)},
        )
    return kid


def trusted() -> dict[str, str]:
    """key_id -> public key (base64) of every pack key not retired."""
    from api.db import engine

    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT key_id, public_key FROM pack_keys WHERE retired_at IS NULL")
        ).fetchall()
    return dict(rows)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Route pack signing key (Stage 35).")
    parser.add_argument("--new", action="store_true", help="make the pack key and register it")
    parser.add_argument("--show", action="store_true", help="print the current key's id")
    args = parser.parse_args(argv)
    if not (args.new or args.show):
        parser.error("give --new or --show")
    private = generate() if args.new else load()
    raw = keys.public_raw(private)
    if args.new:
        register(private)
        print(f"Wrote {key_path()} (keep it off the public API machine; never commit it)")
    print(f"key_id {key_id(raw)}  public {base64.b64encode(raw).decode()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

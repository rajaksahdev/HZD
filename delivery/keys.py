"""Keys of the delivery service (Stage 18).

- VAPID (web push): an ECDSA P-256 key. Browsers subscribe with its public half; the delivery
  service signs each push with the private half (secrets/vapid_key.pem).
- Contact sealing: an X25519 key (delivery/seal.py, secrets/contact_key.pem).
- CONTACT_PEPPER in .env: the key of the hash that finds a subscriber by contact.

Public halves go into the delivery_keys table, where the API reads them. The API never opens
secrets/.

python -m delivery.keys --new      # make the keys (keeps existing ones)
python -m delivery.keys --show     # public keys
"""

import argparse
import base64
import os
import secrets as pysecrets
import sys
from datetime import UTC, datetime
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import select

from api.config import ROOT
from api.db import DeliveryKey, SessionLocal, init_db
from delivery import seal

SECRETS = ROOT / "secrets"
VAPID_PATH = SECRETS / "vapid_key.pem"
CONTACT_PATH = SECRETS / "contact_key.pem"
ENV = ROOT / ".env"


def vapid_public(private: ec.EllipticCurvePrivateKey) -> str:
    """The applicationServerKey browsers want: the uncompressed point, base64url, no padding."""
    raw = private.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _write_pem(path: Path, pem: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(pem)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def load_vapid() -> ec.EllipticCurvePrivateKey:
    return serialization.load_pem_private_key(VAPID_PATH.read_bytes(), password=None)


def load_contact():
    return seal.load(CONTACT_PATH)


def pepper() -> str:
    return os.getenv("CONTACT_PEPPER", "")


def ensure_pepper() -> bool:
    """Add a random CONTACT_PEPPER to .env if it has none. True when one was added."""
    if pepper():
        return False
    text = ENV.read_text("utf-8") if ENV.exists() else ""
    if "CONTACT_PEPPER=" in text and not text.split("CONTACT_PEPPER=", 1)[1].split("\n")[0].strip():
        text = text.replace("CONTACT_PEPPER=", "CONTACT_PEPPER=" + pysecrets.token_urlsafe(32), 1)
    else:
        text = text.rstrip("\n") + f"\nCONTACT_PEPPER={pysecrets.token_urlsafe(32)}\n"
    ENV.write_text(text, "utf-8")
    os.environ["CONTACT_PEPPER"] = text.split("CONTACT_PEPPER=", 1)[1].split("\n")[0].strip()
    return True


def new() -> dict[str, str]:
    """Make whichever keys are missing and publish the public halves."""
    init_db()
    made = []
    if not VAPID_PATH.exists():
        private = ec.generate_private_key(ec.SECP256R1())
        pem = private.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        _write_pem(VAPID_PATH, pem)
        made.append("vapid")
    if not CONTACT_PATH.exists():
        seal.save(seal.new_key(), CONTACT_PATH)
        made.append("contact")
    if ensure_pepper():
        made.append("pepper")
    public = {"vapid": vapid_public(load_vapid()), "contact": seal.public_b64(load_contact())}
    now = datetime.now(UTC)
    with SessionLocal.begin() as session:
        for name, key in public.items():
            row = session.get(DeliveryKey, name)
            if row is None:
                session.add(DeliveryKey(name=name, public_key=key, created_at=now))
            elif row.public_key != key:
                row.public_key, row.created_at = key, now
    return {"made": ",".join(made) or "none", **public}


def public_keys(session) -> dict[str, str]:
    return {k.name: k.public_key for k in session.scalars(select(DeliveryKey))}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--new", action="store_true")
    parser.add_argument("--show", action="store_true")
    args = parser.parse_args(argv)
    if args.new:
        for k, v in new().items():
            print(f"{k}: {v}")
    if args.show:
        with SessionLocal() as session:
            for k, v in public_keys(session).items():
                print(f"{k}: {v}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

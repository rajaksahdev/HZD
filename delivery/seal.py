"""Sealed contact details (Stage 18): the API can lock a phone number or push subscription,
only the delivery service can open it.

X25519 key agreement with a fresh key per message, HKDF-SHA256, then AES-256-GCM: the usual
"sealed box". The public key is in the delivery_keys table; the private key is
secrets/contact_key.pem and is read only by the delivery service, never by the API, as with the
alert signing key (Stage 13). A database leak alone does not expose anyone's number.

Lookups (is this number or browser already subscribed?) use a keyed hash of the contact, so
the database holds no plain contact at all. The API and the delivery service both need it, so
its key is CONTACT_PEPPER in .env, not the private key.
"""

import base64
import hashlib
import hmac
import json
import os
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

INFO = b"hazardlens-contact-v1"


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def new_key() -> X25519PrivateKey:
    return X25519PrivateKey.generate()


def public_b64(private: X25519PrivateKey) -> str:
    raw = private.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    )
    return _b64(raw)


def save(private: X25519PrivateKey, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pem = private.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    path.write_bytes(pem)
    try:
        os.chmod(path, 0o600)
    except OSError:  # Windows: rely on the folder being private
        pass


def load(path: Path) -> X25519PrivateKey:
    return serialization.load_pem_private_key(path.read_bytes(), password=None)


def _key(shared: bytes, ephemeral: bytes, recipient: bytes) -> bytes:
    return HKDF(hashes.SHA256(), 32, salt=ephemeral + recipient, info=INFO).derive(shared)


def seal(public: str, contact: dict) -> str:
    """Lock `contact` for the holder of the private key behind `public`."""
    recipient = X25519PublicKey.from_public_bytes(_unb64(public))
    ephemeral = X25519PrivateKey.generate()
    eph_raw = ephemeral.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    )
    key = _key(ephemeral.exchange(recipient), eph_raw, _unb64(public))
    nonce = os.urandom(12)
    data = json.dumps(contact, separators=(",", ":"), sort_keys=True).encode()
    box = AESGCM(key).encrypt(nonce, data, INFO)
    return ".".join(_b64(x) for x in (eph_raw, nonce, box))


def open_sealed(private: X25519PrivateKey, sealed: str) -> dict:
    eph_raw, nonce, box = (_unb64(x) for x in sealed.split("."))
    recipient = _unb64(public_b64(private))
    shared = private.exchange(X25519PublicKey.from_public_bytes(eph_raw))
    data = AESGCM(_key(shared, eph_raw, recipient)).decrypt(nonce, box, INFO)
    return json.loads(data)


def lookup(pepper: str, channel: str, contact: str) -> str:
    """A keyed hash that finds a subscriber by contact without storing the contact."""
    if not pepper:
        raise ValueError("CONTACT_PEPPER is not set in .env")
    msg = f"{channel}\n{contact}".encode()
    return hmac.new(pepper.encode(), msg, hashlib.sha256).hexdigest()

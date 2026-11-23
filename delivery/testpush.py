"""A local stand-in for a browser's push service (Stage 18), for the demo and the tests.

It plays both ends a browser would: it makes the subscription keys a browser makes (P-256 key
pair and auth secret), receives what the delivery service POSTs to the push endpoint, and
decrypts it with those keys (RFC 8291, aes128gcm). So web push is checked end to end, through
real encryption and VAPID signing, without a browser. The delivery service only POSTs to it
when DELIVERY_ALLOW_LOCAL_PUSH=1.
"""

import base64
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import http_ece
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


class Receiver:
    def __init__(self):
        self.received: list[dict] = []
        received = self.received

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802 (http.server's name)
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                received.append({"path": self.path, "headers": dict(self.headers), "body": body})
                self.send_response(201)
                self.end_headers()

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.private = ec.generate_private_key(ec.SECP256R1())
        self.auth = os.urandom(16)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()

    def subscription(self, name: str = "demo") -> dict:
        """What a browser would send the API after pushManager.subscribe()."""
        point = self.private.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
        )
        host, port = self.server.server_address
        return {
            "endpoint": f"http://{host}:{port}/push/{name}",
            "keys": {"p256dh": _b64(point), "auth": _b64(self.auth)},
        }

    def messages(self) -> list[dict]:
        """Every push received, decrypted, with the VAPID header it came with."""
        out = []
        for item in self.received:
            plain = http_ece.decrypt(
                item["body"], private_key=self.private, auth_secret=self.auth, version="aes128gcm"
            )
            auth = item["headers"].get("Authorization") or item["headers"].get("authorization", "")
            out.append(
                {
                    "payload": json.loads(plain),
                    "vapid": auth.startswith("vapid t="),
                    "ttl": item["headers"].get("TTL") or item["headers"].get("ttl"),
                }
            )
        return out

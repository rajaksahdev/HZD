"""Signing between the SMS bridge and the gateway phone (Stage 40).

The gateway phone (android/gateway, on the phone with the SIM) and the SMS bridge
(delivery/sms_bridge.py) share one random 32-byte key, kept in secrets/sms_gateway.key on the PC
and in the gateway app's private storage. Every request in either direction carries

    X-HZ-Time: unix seconds
    X-HZ-Sign: hex HMAC-SHA256(key, METHOD \\n PATH \\n TIME \\n hex SHA-256(body))

and is refused if the signature is wrong or the time is more than 5 minutes off. The Kotlin core
(android/core Gateway.kt) builds the same string; scripts/android_vectors.py writes the shared
vectors both are tested on.

python -m delivery.gateway --new-key                 make the key (once); it is never printed
python -m delivery.gateway --pair R9ZNC04GP3J        hand it to the gateway app over USB (adb)
"""

import argparse
import hashlib
import hmac
import os
import secrets
import sys
from pathlib import Path

from delivery.keys import SECRETS

KEY_PATH = SECRETS / "sms_gateway.key"
TIME_HEADER = "x-hz-time"
SIGN_HEADER = "x-hz-sign"
WINDOW = 300  # seconds of clock difference accepted


def string_to_sign(method: str, path: str, time: int, body: bytes) -> str:
    return f"{method.upper()}\n{path}\n{time}\n{hashlib.sha256(body).hexdigest()}"


def sign(key: bytes, method: str, path: str, time: int, body: bytes) -> str:
    message = string_to_sign(method, path, time, body).encode()
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def verify(
    key: bytes,
    method: str,
    path: str,
    time: str | None,
    signature: str | None,
    body: bytes,
    now: int,
) -> str | None:
    """None if the request is genuine and fresh, else why not."""
    if not time or not signature:
        return "unsigned"
    try:
        t = int(time)
    except ValueError:
        return "bad time"
    if abs(now - t) > WINDOW:
        return "stale"
    if not hmac.compare_digest(sign(key, method, path, t, body), signature.lower()):
        return "bad signature"
    return None


def load(path: Path = KEY_PATH) -> bytes | None:
    """The shared key, or None when the gateway was never paired."""
    if not path.exists():
        return None
    return bytes.fromhex(path.read_text(encoding="ascii").strip())


def new_key(path: Path = KEY_PATH) -> bytes:
    if path.exists():
        raise FileExistsError(f"{path} exists; delete it first to pair a new gateway phone")
    path.parent.mkdir(parents=True, exist_ok=True)
    key = secrets.token_bytes(32)
    path.write_text(key.hex() + "\n", encoding="ascii")
    if os.name != "nt":
        path.chmod(0o600)
    return key


PACKAGE = "org.hazardlens.gateway"
KEY_FILE = "files/gateway.key"  # in the gateway app's private storage


def pair_calls(serial: str, bridge: str) -> list[list[str]]:
    """The adb calls that pair the gateway app over USB, never over the network: the key goes
    through stdin into the app's private files (not on a command line, which the phone logs),
    then the app is opened with the bridge address."""
    return [
        [
            "-s",
            serial,
            "exec-in",
            "run-as",
            PACKAGE,
            "sh",
            "-c",
            f"'mkdir -p files && cat > {KEY_FILE}'",
        ],
        [
            "-s",
            serial,
            "shell",
            "am",
            "start",
            "-n",
            f"{PACKAGE}/.MainActivity",
            "--es",
            "bridge",
            bridge,
        ],
    ]


def adb() -> str:
    sdk = os.getenv("ANDROID_HOME") or os.path.join(os.getenv("LOCALAPPDATA", ""), "Android", "Sdk")
    exe = Path(sdk) / "platform-tools" / ("adb.exe" if os.name == "nt" else "adb")
    return str(exe) if exe.exists() else "adb"


def main(argv: list[str] | None = None) -> int:
    import subprocess

    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--new-key", action="store_true", help="make the shared key (once)")
    parser.add_argument("--pair", metavar="SERIAL", help="give the key to this phone over USB")
    parser.add_argument(
        "--bridge",
        default="http://127.0.0.1:8030",
        help="the bridge as the phone sees it (adb reverse tcp:8030 tcp:8030)",
    )
    args = parser.parse_args(argv)
    if not (args.new_key or args.pair):
        parser.error("give --new-key and/or --pair SERIAL")
    if args.new_key:
        try:
            new_key()
        except FileExistsError as exc:
            print(exc)
            return 1
        print(f"Gateway key written to {KEY_PATH} (secret: never commit or print it).")
    if args.pair:
        key = load()
        if key is None:
            print("No gateway key: run with --new-key first.")
            return 1
        for i, call in enumerate(pair_calls(args.pair, args.bridge)):
            done = subprocess.run(
                [adb(), *call], input=key.hex() if i == 0 else None, capture_output=True, text=True
            )
            if done.returncode != 0:
                print(f"adb failed: {(done.stderr or done.stdout).strip()[:200]}")
                return done.returncode
        print("Paired: the key is in the gateway app's private storage.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

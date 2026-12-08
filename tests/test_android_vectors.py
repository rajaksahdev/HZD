"""Stage 36: the vectors the Kotlin core is tested against must say what the Python code says.
If Python's canonical form or checks change, these fail until the vectors are rewritten with
`python -m scripts.android_vectors` (and the Kotlin tests then show whether the app agrees)."""

import json
from datetime import datetime
from pathlib import Path

from alerts import keys
from models import route_pack as rp
from scripts import android_vectors as av

ROOT = Path(__file__).resolve().parents[1]
V = json.loads(av.OUT.read_text(encoding="utf-8"))


def test_canonical_vectors_match_python():
    for case in V["canonical"]:
        assert keys.canonical(json.loads(case["json"])).decode() == case["canonical"]


def test_pack_verdicts_match_python():
    names = []
    for c in V["packs"]:
        got = rp.check(c["pack"], V["pack_trusted"], datetime.fromisoformat(c["now"]),
                       c["last_sequence"])  # fmt: skip
        assert got == (c["ok"], c["reason"]), c["name"]
        names.append(c["name"])
    assert {"genuine", "tampered walking time", "signed with the alert key", "expired"} <= set(
        names
    )


def test_alert_verdicts_match_python_in_order():
    from relay.device import Packet, Phone

    a = V["alerts"]
    phone, now = Phone(1), datetime.fromisoformat(a["now"])
    for c in a["sequence"]:
        assert phone.check(Packet(c["body"], 0), a["trusted"], now) == (c["ok"], c["reason"])
    assert any(c["name"] == "signed with the pack key" and not c["ok"] for c in a["sequence"])


def test_unroll_vectors_match_python():
    pack = V["packs"][0]["pack"]
    for c in V["unroll"]:
        row = next(r for r in pack["cells"][c["cell"]][c["profile"]] if r[0] == c["kind"])
        assert [list(p) for p in rp.unroll(pack, row[5])] == c["line"]


def test_vector_keys_are_test_only_and_never_trusted_for_real():
    from sqlalchemy import text

    from api.db import engine

    test_ids = set(V["pack_trusted"]) | set(V["alerts"]["trusted"])
    with engine.connect() as conn:
        real = {r[0] for r in conn.execute(text("SELECT key_id FROM alert_keys"))}
        if conn.execute(text("SELECT to_regclass('pack_keys')")).scalar():
            real |= {r[0] for r in conn.execute(text("SELECT key_id FROM pack_keys"))}
    assert not test_ids & real
    app = json.loads(av.APP_KEYS.read_text(encoding="utf-8"))["keys"]
    assert all(k.startswith("hzp-") for k in app) and not set(app) & test_ids


def test_the_app_never_trusts_an_alert_key_for_packs():
    src = (ROOT / "android/core/src/main/kotlin/org/hazardlens/core/PackStore.kt").read_text(
        encoding="utf-8"
    )
    assert "filterKeys { it.startsWith(RoutePack.KEY_PREFIX) }" in src
    banner = (ROOT / "android/app/src/main/kotlin/org/hazardlens/app/MainActivity.kt").read_text(
        encoding="utf-8"
    )
    assert "TEST — not an official warning" in banner

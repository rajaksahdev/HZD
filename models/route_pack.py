"""Signed evacuation route packs (Stage 35): one file per region pack for phones to keep offline.

python -m alerts.pack_keys --new           once: the pack signing key (never the alert key)
python -m models.route_pack --pack mumbai   build, sign and register the next pack
python -m models.route_pack --all
python -m models.route_pack --check data/processed/route_packs/mumbai_1.json.gz

**What is in a pack** (gzip JSON, `format` "hazardlens.route_pack", version 1):
- `places`: every place a route ends at: [place_id, name, category, lat, lon, capacity, safe];
- `lines`: route fragments [encoded polyline (precision 5, about 1 m), next fragment, vertex].
  Routes to the same places share their ends, so each stretch is stored once: a fragment runs
  until it meets an earlier route, then continues at that fragment's vertex (-1: it ends at the
  place). `unroll` rebuilds a whole line;
- `cells`: per res-8 cell and profile, rows [kind, place index, road km, walking minutes,
  metres on flagged road, line index]. Kinds: shelter, hospital, least_exposed (never safe);
- `region`, `sequence` (one more than the last pack of the region), `created_at`,
  `expires_at` (EXPIRY_DAYS later, accepted 2026-12-08), `profiles`, `note`;
- `key_id` (hzp-...) and `signature`: Ed25519 over the canonical JSON of everything else, the
  same canonical form as alerts (alerts.keys.canonical), with the pack key (alerts.pack_keys).

**What a phone checks** (`check`): the format; a key_id among the pack keys it ships (an alert
key is never one of them, and an alert signed with the pack key fails the alert check because
its key_id is not an alert key); the signature; the expiry; and a sequence newer than the
pack it holds. Any failure keeps the pack it has.
"""

import argparse
import gzip
import hashlib
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import shapely
from sqlalchemy import text

import regions
from alerts import keys, pack_keys
from api.config import settings

FORMAT = "hazardlens.route_pack"
FORMAT_VERSION = 1
EXPIRY_DAYS = 30
OUT_DIR = settings.processed_dir / "route_packs"
NOTE = (
    "Walking routes to places checked against terrain (HazardLens Stage 35). Decision support, "
    "not an official evacuation order: follow the instructions of local authorities. "
    "least_exposed places are not safe by the rule."
)


# --- Polylines (pure) ----------------------------------------------------------------------------


def _enc(value: int) -> str:
    value = ~(value << 1) if value < 0 else value << 1
    out = []
    while value >= 0x20:
        out.append(chr((0x20 | (value & 0x1F)) + 63))
        value >>= 5
    out.append(chr(value + 63))
    return "".join(out)


def encode(points: list[tuple[float, float]], precision: int = 5) -> str:
    """Encoded polyline of (lat, lon) points (Google's algorithm)."""
    f = 10**precision
    out, plat, plon = [], 0, 0
    for lat, lon in points:
        la, lo = round(lat * f), round(lon * f)
        out.append(_enc(la - plat) + _enc(lo - plon))
        plat, plon = la, lo
    return "".join(out)


def decode(s: str, precision: int = 5) -> list[tuple[float, float]]:
    f = 10**precision
    pts, i, lat, lon = [], 0, 0, 0
    while i < len(s):
        vals = []
        for _ in range(2):
            shift = result = 0
            while True:
                b = ord(s[i]) - 63
                i += 1
                result |= (b & 0x1F) << shift
                shift += 5
                if b < 0x20:
                    break
            vals.append(~(result >> 1) if result & 1 else result >> 1)
        lat += vals[0]
        lon += vals[1]
        pts.append((lat / f, lon / f))
    return pts


# --- Signing and checking ------------------------------------------------------------------------


def sign(body: dict, private) -> dict:
    """The body with key_id (hzp-) and signature added."""
    signed = {**body, "key_id": pack_keys.key_id(keys.public_raw(private))}
    signed["signature"] = keys.sign(private, signed)
    return signed


KINDS = {FORMAT: "route pack", "hazardlens.map_pack": "map pack"}  # both signed with the pack key


def check(pack: dict, trusted: dict[str, str], now: datetime, last_sequence: int = 0,
          fmt: str = FORMAT):  # fmt: skip
    """(True, "accepted") or (False, reason). `trusted`: the pack keys a phone ships. `fmt`: the
    format the caller expects (Stage 39 maps use the same check), so a map is never taken for a
    route pack or the other way round."""
    if not isinstance(pack, dict) or pack.get("format") != fmt:
        return False, f"not a {KINDS.get(fmt, 'pack')}"
    if pack.get("format_version") != FORMAT_VERSION:
        return False, "unknown format version"
    kid = pack.get("key_id")
    if not isinstance(kid, str) or not kid.startswith(pack_keys.PREFIX) or kid not in trusted:
        return False, "unknown key"
    if not keys.verify(trusted[kid], pack):
        return False, "bad signature"
    try:
        expires = datetime.fromisoformat(pack["expires_at"])
        seq = int(pack["sequence"])
    except (KeyError, TypeError, ValueError):
        return False, "malformed"
    if expires <= now:
        return False, "expired"
    if seq == last_sequence:
        return False, "repeat"
    if seq < last_sequence:
        return False, "old"
    return True, "accepted"


def write(pack: dict, path: Path) -> tuple[str, int]:
    """gzip JSON with a fixed timestamp, so the same pack gives the same bytes; (sha256, size)."""
    raw = json.dumps(pack, ensure_ascii=False, separators=(",", ":")).encode()
    data = gzip.compress(raw, compresslevel=9, mtime=0)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest(), len(data)


def read(path: Path) -> dict:
    return json.loads(gzip.decompress(Path(path).read_bytes()))


# --- Build ---------------------------------------------------------------------------------------


def body_for(
    pack_name: str, profiles, routes, fragments, places, sequence: int, now,
    areas: dict[str, list[str]] | None = None, area_layer: str | None = None,
) -> dict:  # fmt: skip
    """The unsigned pack (pure).
    - `areas` (Stage 38): {area id: [res-8 cells]} of the pack's area layer (Mumbai wards), so a
      phone can tell from its own cell, offline and without telling anyone, whether an alert
      for an area is for it. Signed with the rest of the pack.
    - `routes`: dicts with cell_id, profile, kind, place_id, road_km, walk_min, flagged_m and
      frag (its first fragment);
    - `fragments`: {(profile, kind, frag): {"line": [(lat, lon)], "next": (frag, vertex) or
      None}};
    - `places`: dicts with place_id, name, category, lat, lon, capacity, safe.
    Only the fragments that the routes reach are kept, renumbered in the order they are met."""
    used = sorted({r["place_id"] for r in routes})
    pmap = {p["place_id"]: p for p in places}
    index = {pid: i for i, pid in enumerate(used)}
    order: dict[tuple, int] = {}
    routes = sorted(routes, key=lambda r: (r["cell_id"], r["profile"], r["kind"]))
    for r in routes:
        key = (r["profile"], r["kind"], r["frag"])
        while key not in order:
            order[key] = len(order)
            nxt = fragments[key]["next"]
            if nxt is None:
                break
            key = (key[0], key[1], nxt[0])
    lines = []
    for key in order:
        f = fragments[key]
        nxt = f["next"]
        tail = [-1, -1] if nxt is None else [order[(key[0], key[1], nxt[0])], nxt[1]]
        lines.append([encode(f["line"]), *tail])
    cells: dict[str, dict[str, list]] = {}
    for r in routes:
        cells.setdefault(r["cell_id"], {}).setdefault(r["profile"], []).append([
            r["kind"], index[r["place_id"]], round(r["road_km"], 2), round(r["walk_min"]),
            round(r["flagged_m"]), order[(r["profile"], r["kind"], r["frag"])],
        ])  # fmt: skip
    return {
        "format": FORMAT,
        "format_version": FORMAT_VERSION,
        "region": pack_name,
        "sequence": sequence,
        "created_at": now.isoformat(timespec="seconds"),
        "expires_at": (now + timedelta(days=EXPIRY_DAYS)).isoformat(timespec="seconds"),
        "profiles": list(profiles),
        "note": NOTE,
        "places": [
            [
                pid,
                pmap[pid]["name"],
                pmap[pid]["category"],
                round(pmap[pid]["lat"], 6),
                round(pmap[pid]["lon"], 6),
                pmap[pid]["capacity"],
                bool(pmap[pid]["safe"]),
            ]
            for pid in used
        ],  # fmt: skip
        "lines": lines,
        "cells": cells,
        **({"area_layer": area_layer, "areas": {a: sorted(c) for a, c in sorted(areas.items())}}
           if areas else {}),
    }  # fmt: skip


def areas_of(pack: dict, cell: str) -> set[str]:
    """The area ids (wards) a res-8 cell overlaps, from a pack's signed map (empty if none)."""
    return {a for a, cells in (pack.get("areas") or {}).items() if cell in cells}


def unroll(pack: dict, line: int) -> list[tuple[float, float]]:
    """The whole route line (lat, lon) that starts at fragment `line`, following the
    pointers, as a phone does (pure)."""
    pts: list[tuple[float, float]] = []
    pos = 0
    while line >= 0:
        enc, nxt, nxt_pos = pack["lines"][line]
        more = decode(enc)[pos:]
        if more and pts and more[0] == pts[-1]:
            more = more[1:]
        pts += more
        line, pos = nxt, nxt_pos
    return pts


def build(pack_name: str, now: datetime | None = None) -> dict:
    from api.db import engine, init_db
    from models.routing import profiles_for

    init_db()
    now = now or datetime.now(UTC)
    private = pack_keys.load()
    kid = pack_keys.register(private)
    with engine.connect() as conn:
        rrows = conn.execute(
            text(
                "SELECT cell_id, profile, kind, place_id, road_km, walk_min, flagged_m, frag "
                "FROM cell_routes WHERE region_id = :r"
            ),
            {"r": pack_name},
        ).fetchall()
        frows = conn.execute(
            text(
                "SELECT profile, kind, frag, next_frag, next_pos, ST_AsBinary(geometry) "
                "FROM route_fragments WHERE region_id = :r"
            ),
            {"r": pack_name},
        ).fetchall()
        prows = (
            conn.execute(
                text(
                    "SELECT place_id, name, category, ST_Y(geometry), ST_X(geometry), capacity, "
                    "safe FROM safe_places WHERE region_id = :r"
                ),
                {"r": pack_name},
            )
            .mappings()
            .all()
        )
        last = conn.execute(
            text("SELECT coalesce(max(sequence), 0) FROM route_packs WHERE region_id = :r"),
            {"r": pack_name},
        ).scalar()
        layer = regions.load(pack_name).area_layer
        arows = conn.execute(
            text(
                "SELECT ca.unit_id, ca.cell_id FROM cell_admin ca JOIN cells c USING (cell_id) "
                "WHERE ca.region_id = :r AND ca.layer = :l AND c.res = 8 AND ca.share > 0"
            ),
            {"r": pack_name, "l": layer},
        ).fetchall()
    if not rrows:
        raise SystemExit(f"no routes for {pack_name}: run python -m models.routing first")
    routes = [{"cell_id": c, "profile": prof, "kind": kind, "place_id": pid, "road_km": km,
               "walk_min": mins, "flagged_m": flag, "frag": fr}
              for c, prof, kind, pid, km, mins, flag, fr in rrows]  # fmt: skip
    fragments = {}
    for prof, kind, fr, nf, npos, wkb in frows:
        coords = shapely.get_coordinates(shapely.from_wkb(bytes(wkb)))
        fragments[(prof, kind, fr)] = {"line": [(lat, lon) for lon, lat in coords],
                                       "next": None if nf is None else (nf, npos)}  # fmt: skip
    places = [{"place_id": p["place_id"], "name": p["name"], "category": p["category"],
               "lat": p["st_y"], "lon": p["st_x"], "capacity": p["capacity"], "safe": p["safe"]}
              for p in prows]  # fmt: skip
    pack = regions.load(pack_name)
    areas: dict[str, list[str]] = {}
    for unit, cell in arows:
        areas.setdefault(unit, []).append(cell)
    body = body_for(pack_name, profiles_for(pack.hazards), routes, fragments, places, last + 1,
                    now, areas=areas, area_layer=layer)  # fmt: skip
    signed = sign(body, private)
    ok, why = check(signed, {kid: pack_keys.trusted()[kid]}, now, last)
    if not ok:
        raise RuntimeError(f"the new pack fails its own check: {why}")
    path = OUT_DIR / f"{pack_name}_{last + 1}.json.gz"
    sha, size = write(signed, path)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO route_packs (region_id, sequence, created_at, expires_at, key_id, "
                "sha256, bytes, cells, path) VALUES (:r, :s, :c, :e, :k, :h, :b, :n, :p)"
            ),
            {
                "r": pack_name,
                "s": last + 1,
                "c": now,
                "e": now + timedelta(days=EXPIRY_DAYS),
                "k": kid,
                "h": sha,
                "b": size,
                "n": len(signed["cells"]),
                "p": path.relative_to(settings.processed_dir).as_posix(),
            },  # fmt: skip
        )
    return {
        "sequence": last + 1,
        "path": str(path),
        "bytes": size,
        "cells": len(signed["cells"]),
        "lines": len(signed["lines"]),
        "places": len(signed["places"]),
        "key_id": kid,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m models.route_pack", description=__doc__)
    parser.add_argument("--pack", choices=regions.names())
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--check", type=Path, help="check a pack file with the registered keys")
    args = parser.parse_args(argv)
    if args.check:
        ok, why = check(read(args.check), pack_keys.trusted(), datetime.now(UTC))
        print(why)
        return 0 if ok else 1
    if not (args.pack or args.all):
        parser.print_help()
        return 1
    for name in regions.names() if args.all else [args.pack]:
        print(name, json.dumps(build(name)), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

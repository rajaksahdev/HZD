"""BMC waterlogging hotspots: the Disaster Management Cell's list of spots that flooded in a
monsoon season. Points (latitude and longitude to 4 decimals, about 10 m), each with the ward
BMC puts it in. One list a season; no account.

BMC said it will put each season's copy at URL. The 2025 list first came by email as a CSV
(2026-12-01); store such a copy with --file. The portal address has not been reached from here
yet, so the live download is untested.

Columns: spot_id, ward, location, latitude, longitude, times_flooded_<YEAR>, last_flooded,
remarks. Quirks:
- The season is only in the name of the count column (times_flooded_2025). If a file carries
  more than one year, the latest is read.
- last_flooded is a calendar day in Mumbai (IST) with no time. It stays a date: a day without a
  time has no UTC equivalent.
- Wards are written as BMC writes them ("F-S", sometimes "F/S"); "F/S" is read as ward_id
  "F-S", the same rule as scripts/load_wards.py. Nothing else is changed.
- remarks is often empty (None).
- A portal can answer 200 with an HTML login or error page. That is refused, not stored.

Bad rows (unknown ward, outside the pilot box, impossible count or date, repeated spot_id) are
dropped and counted with the reason, never fixed. The ward is not checked against the ward
polygons (that needs PostGIS): Andheri Subway, for one, sits on the K-E / K-W boundary.

The raw zone keeps every distinct copy, under the day it arrived, as
hotspots_<UTC time>_<SHA-256 start>_<portal|email>.csv; load() reads the newest.

python -m pipelines.sources.bmc_hotspots               download the list (at most once a day)
python -m pipelines.sources.bmc_hotspots --file X.csv  store a copy BMC sent by email
python -m pipelines.sources.bmc_hotspots --list        the spots in the newest copy, and rejects
"""

import argparse
import csv
import hashlib
import io
import json
import re
import sys
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

import requests
from pydantic import ValidationError

from api.schemas import WaterloggingSpot
from pipelines import store

NAME = "bmc_hotspots"
URL = "https://portal.mcgm.gov.in/irj/go/km/docs/waterlogging_hotspots.csv"
PATTERN = "hotspots_*.csv"  # every copy
DOWNLOADED = "hotspots_*_portal.csv"  # copies taken from URL (the others came by hand)
REQUIRED = ("spot_id", "ward", "location", "latitude", "longitude", "last_flooded")
COUNT = re.compile(r"^times_flooded_(\d{4})$")
NOT_PUBLISHED = (404, 410)


@dataclass
class Rejected:
    line: int  # line in the CSV, header = 1
    spot_id: str | None
    reason: str


@dataclass
class HotspotList:
    season: int
    raw_file: str
    spots: list[WaterloggingSpot]
    rejected: list[Rejected]


# --- Parsing (pure) -------------------------------------------------------------------------


def _header(content: bytes) -> tuple[list[dict], int]:
    """Rows as dicts with lower-case keys, and the season. Raises ValueError if this is not a
    hotspot list: a format change or an error page should stop the run, not lose every row."""
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("not UTF-8 text; ask for the file saved as 'CSV UTF-8'") from exc
    reader = csv.DictReader(io.StringIO(text))
    fields = [(f or "").strip().lower() for f in reader.fieldnames or []]
    years = [int(m.group(1)) for f in fields if (m := COUNT.match(f))]
    missing = [c for c in REQUIRED if c not in fields]
    if missing or not years:
        need = [*missing, *([] if years else ["times_flooded_<YEAR>"])]
        raise ValueError(f"not a BMC hotspot list: missing {', '.join(need)}; header {fields}")
    rows = []
    for row in reader:
        extra = row.pop(None, None)  # more fields than the header: an unquoted comma?
        clean = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
        clean[None] = extra
        rows.append(clean)
    return rows, max(years)


def looks_like_list(content: bytes) -> bool:
    try:
        _header(content)
    except ValueError:
        return False
    return True


def _reason(exc: ValidationError) -> str:
    parts = []
    for err in exc.errors():
        field = ".".join(str(x) for x in err["loc"])
        if field == "ward_id":
            parts.append(f"ward {err['input']!r} is not one of the 24 BMC wards")
        else:
            parts.append(f"{field}: {err['msg']}" if field else err["msg"])
    return "; ".join(parts)


def _number(value: str) -> float | None:
    try:
        return float(value)
    except ValueError:
        return None


def parse(content: bytes, raw_file: str) -> HotspotList:
    rows, season = _header(content)
    min_lon, min_lat, max_lon, max_lat = store.settings.pilot_bbox
    spots, rejected, seen = [], [], set()
    for line, row in enumerate(rows, start=2):
        spot_id = row.get("spot_id") or None
        if row.pop(None):
            rejected.append(Rejected(line, spot_id, "more fields than the header"))
            continue
        if not any(row.values()):
            continue  # blank line at the end of the file
        reasons, spot = [], None
        try:
            spot = WaterloggingSpot(
                spot_id=row["spot_id"],
                ward_id=row["ward"].upper().replace("/", "-"),
                location=row["location"],
                lat=row["latitude"],
                lon=row["longitude"],
                season=season,
                times_flooded=row[f"times_flooded_{season}"],
                last_flooded=row["last_flooded"] or None,
                remarks=row.get("remarks") or None,
                raw_file=raw_file,
            )
        except ValidationError as exc:
            reasons.append(_reason(exc))
        lon, lat = _number(row["longitude"]), _number(row["latitude"])
        if lon is not None and lat is not None:
            if not (min_lon <= lon <= max_lon and min_lat <= lat <= max_lat):
                reasons.append("outside the pilot box")
        if spot_id in seen:
            reasons.append("spot_id repeated")
        if reasons:
            rejected.append(Rejected(line, spot_id, "; ".join(reasons)))
        else:
            seen.add(spot_id)
            spots.append(spot)
    return HotspotList(season, raw_file, spots, rejected)


# --- Raw zone -------------------------------------------------------------------------------


def copies() -> list[Path]:
    """Every stored copy, oldest first, in the order the manifest logged them."""
    log = store.settings.raw_dir / store.MANIFEST
    if not log.exists():
        return []
    files = []
    for line in log.read_text(encoding="utf-8").splitlines():
        entry = json.loads(line)
        path = store.settings.raw_dir / entry["file"]
        if entry["source"] == NAME and path.match(PATTERN) and path.exists():
            files.append(path)
    return files


def _is_new(content: bytes) -> bool:
    held = copies()
    digest = hashlib.sha256(content).hexdigest()
    return not held or store.sha256(held[-1]) != digest


def _write(content: bytes, url: str, day: date, now: datetime, how: str) -> Path:
    """hotspots_<UTC time>_<first 8 of the SHA-256>_<portal|email>.csv: never the same name
    for two different copies, so nothing is overwritten."""
    digest = hashlib.sha256(content).hexdigest()[:8]
    name = f"hotspots_{now:%Y%m%dT%H%M%SZ}_{digest}_{how}.csv"
    return store.write_raw(NAME, day, name, content, url)


def fetch(day: date | None = None, force: bool = False) -> list[Path]:
    """Download the list into the raw zone. Returns the new file, or [] when a copy was already
    taken that day (unless force), the list is not published (404, empty) or nothing changed."""
    now = datetime.now(UTC)
    day = day or now.date()
    if not force and store.latest_raw(NAME, day, DOWNLOADED) is not None:
        return []
    try:
        resp = store.http_get(URL)
    except requests.HTTPError as exc:
        if getattr(exc.response, "status_code", None) in NOT_PUBLISHED:
            return []
        raise
    if not resp.content.strip():
        return []
    if not looks_like_list(resp.content):
        raise ValueError(f"{URL} did not return a hotspot CSV (a login or error page?)")
    if not _is_new(resp.content):
        return []
    return [_write(resp.content, URL, day, now, "portal")]


def add_file(path: Path, received: str = "email from BMC Disaster Management Cell") -> list[Path]:
    """Store a copy that came by hand. Checked like a download; identical copies are skipped.
    The manifest's url says how it came, since there is no URL."""
    content = Path(path).read_bytes()
    _header(content)  # raises if it is not a hotspot list
    if not _is_new(content):
        return []
    now = datetime.now(UTC)
    return [_write(content, f"{received}: {Path(path).name}", now.date(), now, "email")]


def load(path: Path | None = None) -> HotspotList | None:
    """Spots from the newest stored copy (or from `path`), validated. None if none is held."""
    if path is None:
        held = copies()
        if not held:
            return None
        path = held[-1]
    path = Path(path)
    try:
        raw_file = path.relative_to(store.settings.raw_dir).as_posix()
    except ValueError:
        raw_file = path.name
    return parse(path.read_bytes(), raw_file)


# --- Command line ---------------------------------------------------------------------------


def _report(hl: HotspotList, show_spots: bool) -> None:
    print(f"{hl.raw_file}: season {hl.season}, {len(hl.spots)} spots kept, "
          f"{len(hl.rejected)} rejected")  # fmt: skip
    if show_spots:
        for s in hl.spots:
            print(f"  {s.spot_id:<8} {s.ward_id:<4} {s.location:<28} {s.lat:.4f},{s.lon:.4f}  "
                  f"x{s.times_flooded}  last {s.last_flooded or '-'}")  # fmt: skip
    for r in hl.rejected:
        print(f"  rejected line {r.line} ({r.spot_id or 'no id'}): {r.reason}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="BMC waterlogging hotspot list.")
    parser.add_argument("--file", type=Path, help="store a copy received by hand")
    parser.add_argument("--list", action="store_true", help="show the newest stored copy")
    parser.add_argument("--force", action="store_true", help="download again today")
    args = parser.parse_args(argv)
    if not args.list:
        try:
            new = add_file(args.file) if args.file else fetch(force=args.force)
        except (ValueError, RuntimeError, requests.RequestException) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        print(f"stored {new[0]}" if new else "no new copy (already held, unchanged or absent)")
    hl = load()
    if hl is None:
        print("no copy held yet")
        return 0 if not args.list else 1
    _report(hl, show_spots=args.list)
    return 0


if __name__ == "__main__":
    sys.exit(main())

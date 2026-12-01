"""BMC monsoon waterlogging hotspots: the Disaster Management Cell's list of spots that flooded in
a season. One CSV a year; no account.

BMC says it puts each season's list at URL below. The first copy (2025) came by email, so a
local file can be imported with --file; it is stored and logged exactly like a download.

Columns BMC sends (header names are matched without case or spaces):
  spot_id                BMC's id, e.g. WL-001; unique in a file
  ward                   ward as BMC writes it (F-S, F/S, k-w ...)
  location               place name
  latitude, longitude    WGS84 degrees
  times_flooded_YYYY     times the spot flooded in season YYYY; the year in the name is the
                         season, so the column is renamed every year
  last_flooded           YYYY-MM-DD, last flooding of the season (may be empty)
  remarks                free text (may be empty)

Checks, row by row. A row that fails one is left out of the clean list and reported:
  - spot_id present and not repeated; ward one of the 24; location present
  - latitude and longitude numbers inside the pilot area and inside a ward polygon
  - times_flooded a whole number, 0 or more
  - last_flooded empty or a date in the season year, not in the future
Kept with a warning: the point lies in a different ward from the one BMC names (spots on a
ward boundary, such as the railway subways, often do). Both wards are kept: ward_id is BMC's,
ward_at_point the polygon's. Without the ward file (python -m scripts.load_wards) the ward
polygon checks are skipped and the run says so.

The download is checked before it is stored: an HTML page (the portal's login or error page)
or a file without the expected columns is refused and nothing is written. An identical file
already in the raw zone is not stored twice.

Raw zone    raw/bmc_hotspots/YYYY/MM/DD/waterlogging_hotspots_<season>_<UTC time>.csv,
            logged in raw/manifest.jsonl with its checksum
Clean zone  processed/bmc_hotspots/<season>.csv: spot_id, season, ward_id, ward_at_point,
            location, lat, lon, times_flooded, last_flooded, remarks
Problems    processed/qc_log.jsonl, one line per rejected row or warning

python -m pipelines.sources.bmc_hotspots                    download this year's list
python -m pipelines.sources.bmc_hotspots --file PATH        import a copy BMC sent
python -m pipelines.sources.bmc_hotspots --check PATH       check a file, store nothing
python -m pipelines.sources.bmc_hotspots --list             seasons stored and their spot counts

In code: spots() returns the clean list of the newest season (or spots(2025) for one season),
with lat and lon, ready for the route and report checks.
"""

import argparse
import csv
import hashlib
import io
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path

import pandas as pd
from shapely.geometry import Point

from api.config import settings
from pipelines import store
from pipelines.labels import WARD_IDS
from pipelines.qc import QC_LOG
from scripts.load_wards import ward_id_from_name

NAME = "bmc_hotspots"
URL = "https://portal.mcgm.gov.in/irj/go/km/docs/waterlogging_hotspots.csv"
REQUIRED = ["spot_id", "ward", "location", "latitude", "longitude", "last_flooded"]
SEASON_COLUMN = re.compile(r"^times_flooded_(\d{4})$")
CLEAN_COLUMNS = [
    "spot_id",
    "season",
    "ward_id",
    "ward_at_point",
    "location",
    "lat",
    "lon",
    "times_flooded",
    "last_flooded",
    "remarks",
]


class NotAHotspotFile(ValueError):
    """The file is not a BMC hotspot list (wrong columns, HTML page, empty). Nothing is stored."""


@dataclass
class Checked:
    season: int
    spots: pd.DataFrame  # CLEAN_COLUMNS
    rejected: list[str] = field(default_factory=list)  # "line N (spot_id): reason"
    warnings: list[str] = field(default_factory=list)
    wards_checked: bool = False


@dataclass(frozen=True)
class Issue:
    """One line in processed/qc_log.jsonl, in the same shape as pipelines.qc issues."""

    check: str
    severity: str
    variable: str
    message: str
    count: int = 1


# --- Parsing and checks (pure) --------------------------------------------------------------


def decode(content: bytes) -> str:
    """UTF-8 (with or without Excel's byte-order mark), else Windows-1252."""
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return content.decode("cp1252")


def _header(name: str) -> str:
    return re.sub(r"[\s\-]+", "_", name.strip().lower())


def read_table(content: bytes) -> tuple[int, list[dict]]:
    """The season and the rows (header names normalised). Raises NotAHotspotFile."""
    text = decode(content).strip()
    if not text:
        raise NotAHotspotFile("the file is empty")
    if text.startswith("<"):
        raise NotAHotspotFile(
            "got an HTML page, not a CSV (the portal may want a login or the file has moved)"
        )
    reader = csv.DictReader(io.StringIO(text))
    headers = [_header(h) for h in (reader.fieldnames or [])]
    missing = [c for c in REQUIRED if c not in headers]
    seasons = sorted({int(m.group(1)) for h in headers if (m := SEASON_COLUMN.match(h))})
    if missing or len(seasons) != 1:
        need = ", ".join(missing + ([] if len(seasons) == 1 else ["times_flooded_YYYY (one)"]))
        raise NotAHotspotFile(f"columns missing or ambiguous: {need}; header was {headers}")
    rows = []
    for raw in reader:
        row = {_header(k): (v or "").strip() for k, v in raw.items() if k is not None}
        if any(row.values()):  # skip blank lines Excel leaves at the end
            rows.append(row)
    if not rows:
        raise NotAHotspotFile("the file has a header but no rows")
    return seasons[0], rows


def ward_id(value: str) -> str:
    """'F/S', 'f-s', 'F S', 'Ward F/S' -> 'F-S'."""
    value = re.sub(r"^ward\s+", "", value.strip(), flags=re.IGNORECASE)
    return ward_id_from_name(re.sub(r"\s+", "-", value))


def check(content: bytes, wards=None, today: date | None = None) -> Checked:
    """Check a hotspot file. wards: GeoDataFrame with ward_id and geometry, or None to skip the
    polygon checks. Raises NotAHotspotFile when no row can be read at all."""
    today = today or datetime.now(UTC).date()
    season, rows = read_table(content)
    count_col = f"times_flooded_{season}"
    min_lon, min_lat, max_lon, max_lat = settings.pilot_bbox
    out = Checked(season, pd.DataFrame(columns=CLEAN_COLUMNS), wards_checked=wards is not None)
    if season > today.year:
        raise NotAHotspotFile(f"season {season} is in the future")
    seen: dict[str, int] = {}
    kept = []
    for n, row in enumerate(rows, start=2):  # line 1 is the header
        sid = row.get("spot_id", "")
        where = f"line {n} ({sid or 'no spot_id'})"
        reasons = []
        if not sid:
            reasons.append("spot_id is empty")
        elif sid in seen:
            reasons.append(f"spot_id repeats line {seen[sid]}")
        else:
            seen[sid] = n
        ward = ward_id(row.get("ward", ""))
        if ward not in WARD_IDS:
            reasons.append(f"ward {row.get('ward', '')!r} is not one of the 24 wards")
        if not row.get("location"):
            reasons.append("location is empty")
        try:
            lat, lon = float(row["latitude"]), float(row["longitude"])
        except ValueError:
            lat = lon = None
            reasons.append("latitude and longitude must be numbers")
        at_point = ""
        if lat is not None:
            if not (min_lat <= lat <= max_lat and min_lon <= lon <= max_lon):
                reasons.append(f"point {lat}, {lon} is outside the Mumbai pilot area")
            elif wards is not None:
                inside = wards.loc[wards.contains(Point(lon, lat)), "ward_id"].tolist()
                if not inside:
                    reasons.append(f"point {lat}, {lon} is in none of the 24 wards")
                else:
                    at_point = inside[0]
        times = row.get(count_col, "")
        if not re.fullmatch(r"\d+", times):
            reasons.append(f"{count_col} must be a whole number, got {times!r}")
        last = row.get("last_flooded", "")
        if last:
            try:
                last_day = date.fromisoformat(last)
            except ValueError:
                reasons.append(f"last_flooded {last!r} is not YYYY-MM-DD")
            else:
                if last_day.year != season:
                    reasons.append(f"last_flooded {last} is not in the {season} season")
                elif last_day > today:
                    reasons.append(f"last_flooded {last} is in the future")
        if reasons:
            out.rejected.append(f"{where}: " + "; ".join(reasons))
            continue
        if at_point and at_point != ward:
            out.warnings.append(
                f"{where}: BMC names ward {ward}, the point is in ward {at_point} (kept)"
            )
        if times == "0" and last:
            out.warnings.append(f"{where}: flooded 0 times but last_flooded is {last} (kept)")
        kept.append(
            {
                "spot_id": sid,
                "season": season,
                "ward_id": ward,
                "ward_at_point": at_point,
                "location": row["location"],
                "lat": lat,
                "lon": lon,
                "times_flooded": int(times),
                "last_flooded": last,
                "remarks": row.get("remarks", ""),
            }
        )
    out.spots = pd.DataFrame(kept, columns=CLEAN_COLUMNS)
    same_place = out.spots[out.spots.duplicated(["lat", "lon"], keep=False)]
    for (lat, lon), group in same_place.groupby(["lat", "lon"]):
        ids = ", ".join(group["spot_id"])
        out.warnings.append(f"spots {ids} share the point {lat}, {lon} (kept)")
    return out


# --- Storing --------------------------------------------------------------------------------


def clean_path(season: int) -> Path:
    return settings.processed_dir / NAME / f"{season}.csv"


def stored_copy(content: bytes) -> str | None:
    """The raw file already holding exactly these bytes, if any."""
    manifest = settings.raw_dir / store.MANIFEST
    if not manifest.exists():
        return None
    digest = hashlib.sha256(content).hexdigest()
    for line in manifest.read_text(encoding="utf-8").splitlines():
        entry = json.loads(line)
        if entry.get("source") == NAME and entry.get("sha256") == digest:
            return entry["file"]
    return None


def log_issues(result: Checked) -> None:
    issues = [Issue("row", "error", "row", m) for m in result.rejected]
    issues += [Issue("row", "warning", "row", m) for m in result.warnings]
    if not result.wards_checked:
        issues.append(Issue("schema", "warning", "ward", "ward file missing: points not checked"))
    if not issues:
        return
    settings.processed_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).isoformat(timespec="seconds")
    day = date(result.season, 1, 1).isoformat()
    with (settings.processed_dir / QC_LOG).open("a", encoding="utf-8") as f:
        for issue in issues:
            entry = {"source": NAME, "day": day, "checked_at": stamp, **asdict(issue)}
            f.write(json.dumps(entry) + "\n")


def ingest(content: bytes, url: str, wards=None, now: datetime | None = None) -> Checked:
    """Check, then store the raw file (unless already stored) and write the clean list."""
    now = now or datetime.now(UTC)
    result = check(content, wards, today=now.date())
    if result.spots.empty:
        raise NotAHotspotFile("no row passed the checks:\n  " + "\n  ".join(result.rejected))
    if stored_copy(content) is None:
        name = f"waterlogging_hotspots_{result.season}_{now:%Y%m%dT%H%M%SZ}.csv"
        store.write_raw(NAME, now.date(), name, content, url)
    path = clean_path(result.season)
    path.parent.mkdir(parents=True, exist_ok=True)
    result.spots.to_csv(path, index=False)
    log_issues(result)
    return result


def fetch(url: str = URL) -> bytes:
    return store.http_get(url).content


def load_wards():
    """Ward polygons, or None when the ward file has not been downloaded yet."""
    from pipelines import static

    try:
        return static.load_wards()
    except FileNotFoundError:
        return None


# --- Reading back ---------------------------------------------------------------------------


def seasons() -> list[int]:
    folder = settings.processed_dir / NAME
    return sorted(int(p.stem) for p in folder.glob("*.csv") if p.stem.isdigit())


def spots(season: int | None = None) -> pd.DataFrame:
    """The clean hotspot list of a season (default: the newest stored). Empty when none."""
    if season is None:
        stored = seasons()
        if not stored:
            return pd.DataFrame(columns=CLEAN_COLUMNS)
        season = stored[-1]
    path = clean_path(season)
    if not path.exists():
        return pd.DataFrame(columns=CLEAN_COLUMNS)
    return pd.read_csv(path, dtype={"ward_at_point": str, "remarks": str}, keep_default_na=False)


# --- Command line ---------------------------------------------------------------------------


def report(result: Checked, stored: bool) -> None:
    total = len(result.spots) + len(result.rejected)
    print(f"season {result.season}: {len(result.spots)} of {total} spots kept")
    if not result.wards_checked:
        print(
            "ward file not found, so points were not checked against wards. "
            "Run: python -m scripts.load_wards"
        )
    for message in result.rejected:
        print(f"  rejected  {message}")
    for message in result.warnings:
        print(f"  warning   {message}")
    if stored:
        print(f"clean list: {clean_path(result.season)}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="BMC monsoon waterlogging hotspot list.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--file", type=Path, help="import a copy BMC sent instead of downloading")
    group.add_argument("--check", type=Path, metavar="PATH", help="check a file, store nothing")
    group.add_argument("--list", action="store_true", help="seasons stored")
    parser.add_argument("--url", default=URL, help=f"download address (default {URL})")
    args = parser.parse_args(argv)

    if args.list:
        for season in seasons():
            table = spots(season)
            print(f"{season}: {len(table)} spots in {table['ward_id'].nunique()} wards")
        if not seasons():
            print("no hotspot list stored yet")
        return 0

    wards = load_wards()
    try:
        if args.check:
            result = check(args.check.read_bytes(), wards)
            report(result, stored=False)
            return 1 if result.rejected else 0
        if args.file:
            content = args.file.read_bytes()
            origin = f"file:{args.file.resolve().name} (sent by BMC; published at {args.url})"
        else:
            content, origin = fetch(args.url), args.url
        result = ingest(content, origin, wards)
    except NotAHotspotFile as exc:
        print(f"not stored: {exc}", file=sys.stderr)
        return 1
    report(result, stored=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

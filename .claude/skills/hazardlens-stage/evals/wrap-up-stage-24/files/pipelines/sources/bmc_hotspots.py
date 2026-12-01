"""BMC waterlogging hotspots: points where Mumbai floods often, from the BMC disaster cell (Stage 24).

A list of records, not a grid, so it is polled on its own like sachet.py:

python -m pipelines.sources.bmc_hotspots              fetch this season's list
python -m pipelines.sources.bmc_hotspots --list       hotspots stored, by ward

The raw CSV is kept unchanged in data/raw/bmc_hotspots/YYYY/MM/DD/ with its checksum in the
manifest. Rows outside the 24 wards or the pilot box are dropped and counted.
"""

import argparse
import csv
import io
import sys
from datetime import UTC, date, datetime
from pathlib import Path

from pydantic import BaseModel, ValidationError, field_validator, model_validator

from api.config import settings
from pipelines import store

NAME = "bmc_hotspots"
URL = "https://portal.mcgm.gov.in/irj/go/km/docs/waterlogging_hotspots.csv"
WARDS = {
    "A", "B", "C", "D", "E", "F-N", "F-S", "G-N", "G-S", "H-E", "H-W", "K-E",
    "K-W", "L", "M-E", "M-W", "N", "P-N", "P-S", "R-N", "R-S", "R-C", "S", "T",
}  # fmt: skip


class Hotspot(BaseModel):
    spot_id: str
    ward_id: str
    location: str
    lat: float
    lon: float
    times_flooded: int
    last_flooded: date | None = None

    @field_validator("ward_id")
    @classmethod
    def known_ward(cls, v: str) -> str:
        if v not in WARDS:
            raise ValueError(f"unknown ward {v!r}")
        return v

    @field_validator("times_flooded")
    @classmethod
    def not_negative(cls, v: int) -> int:
        if v < 0:
            raise ValueError("times_flooded below 0")
        return v

    @model_validator(mode="after")
    def in_pilot_box(self):
        min_lon, min_lat, max_lon, max_lat = settings.pilot_bbox
        if not (min_lon <= self.lon <= max_lon and min_lat <= self.lat <= max_lat):
            raise ValueError(f"{self.lat},{self.lon} outside the pilot box")
        return self


def fetch(day: date | None = None) -> Path | None:
    """Download the list once per day into the raw zone. None if today's copy is there."""
    day = day or datetime.now(UTC).date()
    name = f"hotspots-{day:%Y%m%d}.csv"
    if (store.raw_dir(NAME, day) / name).exists():
        return None
    resp = store.http_get(URL)
    return store.write_raw(NAME, day, name, resp.content, URL)


def parse(content: bytes) -> tuple[list[Hotspot], list[str]]:
    """Valid hotspots, and one reason per dropped row."""
    good, bad = [], []
    for n, row in enumerate(csv.DictReader(io.StringIO(content.decode("utf-8-sig"))), start=2):
        try:
            good.append(
                Hotspot(
                    spot_id=row["spot_id"],
                    ward_id=row["ward"].strip(),
                    location=row["location"].strip(),
                    lat=row["latitude"],
                    lon=row["longitude"],
                    times_flooded=row["times_flooded_2025"],
                    last_flooded=row.get("last_flooded") or None,
                )
            )
        except (ValidationError, KeyError) as exc:
            bad.append(f"line {n}: {exc.__class__.__name__}: {str(exc).splitlines()[0]}")
    return good, bad


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--list", action="store_true")
    args = parser.parse_args(argv)
    if not args.list:
        path = fetch()
        print(f"saved {path}" if path else "today's list already saved")
    files = sorted(settings.raw_dir.glob(f"{NAME}/*/*/*/hotspots-*.csv"))
    if not files:
        print("no hotspot list saved yet")
        return 1
    good, bad = parse(files[-1].read_bytes())
    for h in sorted(good, key=lambda h: (h.ward_id, -h.times_flooded)):
        print(f"{h.ward_id:4} {h.times_flooded:2}x  {h.location}")
    print(f"{len(good)} hotspots, {len(bad)} rows dropped")
    for reason in bad:
        print(f"  dropped {reason}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

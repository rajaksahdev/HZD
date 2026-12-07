"""BIPAD, Nepal's disaster information portal (NDRRMA), incident list (Stage 30b).

python -m pipelines.events --region nepal_bagmati      fetches once if nothing is on disk

The public API (https://bipadportal.gov.np/api/v1/incident/, no key) lists every reported
incident with a point, a date and a hazard. Three hazards are kept: landslide (17), flood (11)
and glacial lake outburst (26), the whole country from 2011, saved unchanged to the raw zone
(one JSON file per hazard, logged with its SHA-256). Only verified and approved incidents
become labels, and only for packs in Nepal.

The point is often the centre of the municipal ward the incident was reported in, so it is
taken as accurate to about 1 km. The date is the Nepal calendar day the portal gives (Nepal
is 15 minutes ahead of IST; dates are kept as given, like every other source).
"""

import json
from datetime import UTC, date, datetime
from pathlib import Path

from api.config import settings
from pipelines import catalog, store

NAME = "bipad"
BASE = "https://bipadportal.gov.np/api/v1/incident/"
HAZARDS = {17: "landslide", 11: "flood", 26: "glof"}
PAGE = 2000
ACCURACY_M = 1000.0
TITLE = "BIPAD incident list (Government of Nepal, NDRRMA)"
LICENCE = "Government of Nepal open portal; terms not stated on the API (confirm)"
CITATION = "BIPAD Portal, National Disaster Risk Reduction and Management Authority, Nepal"


def link(incident_id: int) -> str:
    return f"{BASE}{incident_id}/"


def latest(hazard_id: int) -> Path | None:
    files = sorted(settings.raw_dir.glob(f"{NAME}/*/*/*/incidents_hazard{hazard_id}.json"))
    return files[-1] if files else None


def fetch(get=store.http_get) -> list[Path]:
    """Every incident of the three hazards, paged; reuses files already on disk."""
    paths = []
    for hazard_id in HAZARDS:
        path = latest(hazard_id)
        if path is None:
            found, offset = [], 0
            while True:
                page = get(BASE, params={"hazard": hazard_id, "limit": PAGE, "offset": offset,
                                         "ordering": "id"}, timeout=180).json()  # fmt: skip
                found += page["results"]
                if len(page["results"]) < PAGE:
                    break
                offset += PAGE
            body = json.dumps({"hazard": hazard_id, "results": found}, ensure_ascii=False)
            path = store.write_raw(
                NAME, datetime.now(UTC).date(), f"incidents_hazard{hazard_id}.json",
                body.encode("utf-8"), f"{BASE}?hazard={hazard_id}",
            )  # fmt: skip
        paths.append(path)
    catalog.record(
        NAME, title=TITLE, url=BASE, licence=LICENCE, citation=CITATION,
        date_range=_held_range(paths), variables=["incident point, date, hazard, title"],
        files=paths,
    )  # fmt: skip
    return paths


def _held_range(paths) -> str:
    days = [r["incidentOn"][:10] for p in paths for r in _read(p) if r.get("incidentOn")]
    return f"{min(days)} to {max(days)}" if days else "none"


def _read(path: Path) -> list[dict]:
    return json.loads(Path(path).read_text(encoding="utf-8"))["results"]


def rows(pack, incidents: dict[int, list[dict]] | None = None) -> list[dict]:
    """Event rows (pipelines.events) for a pack in Nepal: verified incidents inside its bbox."""
    if pack.country != "NPL":
        return []
    if incidents is None:
        incidents = {h: _read(p) for h, p in zip(HAZARDS, fetch(), strict=True)}
    min_lon, min_lat, max_lon, max_lat = pack.bbox
    out = []
    for hazard_id, found in incidents.items():
        for r in found:
            point = (r.get("point") or {}).get("coordinates")
            if not (r.get("verified") and r.get("approved") and point and r.get("incidentOn")):
                continue
            lon, lat = float(point[0]), float(point[1])
            if not (min_lon <= lon <= max_lon and min_lat <= lat <= max_lat):
                continue
            out.append({
                "event_id": f"bipad:{r['id']}", "region_id": pack.name,
                "hazard": HAZARDS[hazard_id], "label": 1,
                "day": date.fromisoformat(r["incidentOn"][:10]), "lat": lat, "lon": lon,
                "accuracy_m": ACCURACY_M, "source": "bipad", "source_url": link(r["id"]),
                "evidence": "official", "confidence": "medium", "title": r.get("title"),
                "notes": f"BIPAD source {r.get('source')}; point taken as ward-level (1 km)",
            })  # fmt: skip
    return out

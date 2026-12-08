"""HazardLens MCP server (Stage 42), stdio only.

Read tools call the public API's own GET routes in-process (`api.main.app` through an ASGI
transport), so an assistant sees exactly what the map sees, and they are marked read-only. One
tool writes: `run_replay` runs the Stage 29a time machine and stores the result in the separate
replay database (`hazardlens_replay`), marked `readOnlyHint: false` (decision 3, 2026-12-01).

No tool approves, sends or cancels an alert, nothing here imports `alerts`, and nothing reads a
private key. Everything an assistant gets carries the TEST note: HazardLens is decision support,
and official warnings come from IMD, NDMA, the state and NDRRMA.
"""

import logging
from datetime import date, datetime
from typing import Any, Literal

import httpx
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

logging.getLogger("httpx").setLevel(logging.WARNING)  # stdout is the protocol; keep stderr quiet

NOTE = (
    "HazardLens is a TEST decision-support prototype, not a warning service. Official "
    "warnings come from IMD, NDMA, the state disaster authority and, in Nepal, NDRRMA."
)
INSTRUCTIONS = (
    "Tools for the HazardLens early-warning prototype: region packs (Mumbai and five hill "
    "areas), Mumbai ward risk, safe places, walking routes per hazard profile, glacial-lake "
    "what-ifs and past-event replays. "
    + NOTE
    + " Never present any result as an official warning or an evacuation order. Nothing here "
    "can approve, send or cancel an alert: that is done only by an operator with two factors."
)
READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True,
                       openWorldHint=False)  # fmt: skip
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True,
                        openWorldHint=False)  # fmt: skip
MAX_ROWS = 200

Hazard = Literal["flood", "heat", "landslide"]
Profile = Literal["none", "flood", "landslide"]

server = MCPServer(name="hazardlens", title="HazardLens (TEST)", instructions=INSTRUCTIONS,
                   version="0.42.0")  # fmt: skip


async def get(path: str, **params: Any) -> Any:
    """GET from the HazardLens API in-process. GET only: this server never writes through it."""
    from api.main import app

    params = {k: v for k, v in params.items() if v is not None}
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://hazardlens") as client:
        r = await client.get(path, params=params, timeout=120)
    if r.status_code != 200:
        try:
            detail = r.json().get("detail", r.text)
        except ValueError:
            detail = r.text
        raise ToolError(f"{r.status_code}: {detail}")
    return r.json()


def _noted(out: dict) -> dict:
    return {**out, "hazardlens_note": NOTE}


def _rows(rows: list, limit: int) -> tuple[list, bool]:
    limit = max(1, min(limit, MAX_ROWS))
    return rows[:limit], len(rows) > limit


# --- Regions and the command center ---------------------------------------------------------


@server.tool(annotations=READ)
async def list_regions() -> dict:
    """Every region pack: name, title, country, bbox, languages, whether it has a live forecast
    (only Mumbai), cells, people, districts and labelled events."""
    return _noted(await get("/v1/regions"))


@server.tool(annotations=READ)
async def region_overview(region: str) -> dict:
    """The command-center picture of one region: people, safe shelters and capacity, people over
    2 km from a safe shelter, walking-time shares per hazard profile, busiest shelters, glacial
    lakes, the phones' route pack and the live ensemble. TEST planning picture."""
    return _noted(await get(f"/v1/regions/{region}/command"))


@server.tool(annotations=READ)
async def cell_at(region: str, lat: float, lon: float) -> dict:
    """The region's H3 res-8 cell holding a point, with its people (for routes and safe places)."""
    return _noted(await get(f"/v1/regions/{region}/cell", lat=lat, lon=lon))


# --- Mumbai live risk -----------------------------------------------------------------------


@server.tool(annotations=READ)
async def mumbai_point_risk(lat: float, lon: float, hazard: Hazard = "flood") -> dict:
    """Mumbai only: the risk level of the ward holding a point, from the latest risk run."""
    return _noted(await get("/v1/risk", lat=lat, lon=lon, hazard=hazard))


@server.tool(annotations=READ)
async def mumbai_ward_risk(ward_id: str, hazard: Hazard = "flood") -> dict:
    """Mumbai only: one BMC ward's risk (ward ids such as A, F-N, K-W) from the latest run."""
    return _noted(await get(f"/v1/wards/{ward_id}/risk", hazard=hazard))


@server.tool(annotations=READ)
async def mumbai_alerts(hazard: Hazard | None = None, ward_id: str | None = None) -> dict:
    """Mumbai: HazardLens alerts in force (every one is TEST unless an operator ran it live)
    beside the official SACHET alerts. Read only: alerts cannot be approved or sent here."""
    ours = await get("/v1/alerts", hazard=hazard, ward_id=ward_id)
    official = await get("/v1/official-alerts", ward_id=ward_id)
    return _noted({"hazardlens_alerts": ours, "official_alerts": official})


# --- Safe places and routes -----------------------------------------------------------------


@server.tool(annotations=READ)
async def safe_places(region: str, safe_only: bool = True, category: str | None = None,
                      limit: int = 50) -> dict:  # fmt: skip
    """Candidate shelters and hospitals with the terrain checks they passed or failed (height
    above drainage, slope, steep ground above, lake corridors, road access) and capacity
    (floor area / 3.5 m2, an upper bound). Not an official shelter list. Most crowded first."""
    out = await get(f"/v1/regions/{region}/safe-places", safe=safe_only or None,
                    category=category, limit=MAX_ROWS * 50)  # fmt: skip
    places = sorted(out["places"], key=lambda p: -(p.get("people_nearest") or 0))
    out["places"], out["truncated"] = _rows(places, limit)
    return _noted(out)


@server.tool(annotations=READ)
async def shelter_gaps(region: str, km: float = 2.0, limit: int = 50) -> dict:
    """Populated cells whose nearest safe shelter is further than `km`, most people first."""
    out = await get(f"/v1/regions/{region}/safe-places/gaps", km=km)
    out["gaps"], out["truncated"] = _rows(out["gaps"], limit)
    return _noted(out)


@server.tool(annotations=READ)
async def cell_safe_places(region: str, cell_id: str) -> dict:
    """The nearest safe shelter, safe hospital and least-exposed fallback for one res-8 cell."""
    return _noted(await get(f"/v1/regions/{region}/cells/{cell_id}/safe-places"))


@server.tool(annotations=READ)
async def walking_routes(region: str, cell_id: str, profile: Profile | None = None,
                         with_geometry: bool = False) -> dict:  # fmt: skip
    """Walking routes from a res-8 cell to its nearest safe shelter, safe hospital and (where
    quicker) least-exposed place, per hazard profile: road km, minutes on foot, metres on a
    flagged road. Least-exposed places are NOT safe by the rule. Not an evacuation order."""
    out = await get(f"/v1/regions/{region}/cells/{cell_id}/routes", profile=profile)
    routes = []
    for f in out.pop("features"):
        r = dict(f["properties"])
        if with_geometry:
            r["line"] = f["geometry"]["coordinates"]
        else:
            r["points"] = len(f["geometry"]["coordinates"])
        routes.append(r)
    out.pop("type", None)
    out["routes"] = routes
    return _noted(out)


@server.tool(annotations=READ)
async def route_pack_info(region: str) -> dict:
    """The newest signed route pack phones download for a region: sequence, expiry, size,
    SHA-256 and the public pack key id (packs are signed with the pack key, never the alert key)."""
    return _noted(await get(f"/v1/regions/{region}/route-pack/info"))


# --- Glacial lakes --------------------------------------------------------------------------


@server.tool(annotations=READ)
async def glacial_lakes(region: str, limit: int = 20) -> dict:
    """Hi-MAG glacial lakes of 0.1 km2 or more: where the water would go and how many people
    a burst would reach within 1, 3 and 6 hours at 10 m/s. Most people within 3 h first."""
    out = await get(f"/v1/regions/{region}/lakes")
    lakes = sorted(out["lakes"], key=lambda x: -x.get("people_3h", 0))
    out["lakes"], out["truncated"] = _rows(lakes, limit)
    return _noted(out)


@server.tool(annotations=READ)
async def lake_burst_whatif(region: str, gl_id: str, limit: int = 50) -> dict:
    """A what-if for a burst at one lake: the corridor cells in order of arrival, with km along
    the path, hours at 10 m/s (fast) and 2.5 m/s (slow) and people. Not a forecast that it will
    burst, and never an alert."""
    out = await get(f"/v1/regions/{region}/lakes/{gl_id}/countdown")
    cells = [f["properties"] for f in out.pop("features")]
    out.pop("path", None)
    out.pop("type", None)
    out["cell_count"] = len(cells)
    out["people_within_1h"] = sum(c["people"] or 0 for c in cells if c["fast_h"] <= 1)
    out["people_within_3h"] = sum(c["people"] or 0 for c in cells if c["fast_h"] <= 3)
    peopled = [c for c in cells if c["people"]]
    out["cells"], out["truncated"] = _rows(peopled, limit)
    return _noted(out)


# --- Replays (Stage 29) ---------------------------------------------------------------------


@server.tool(annotations=READ)
async def replay_summary(region: str, limit: int = 60) -> dict:
    """Read only: the region's labelled disaster days and what the Stage 29 time machine showed
    on the morning of each (the level where it happened, cells at orange or red), or why a day
    could not be replayed. Results are TEST and never feed a model or an alert."""
    out = await get(f"/v1/regions/{region}/events")
    out.pop("points", None)
    days = out["days"]
    out["replayed_days"] = sum(1 for d in days if d.get("replay"))
    for d in days:
        d.pop("points", None)
    out["days"], out["truncated"] = _rows(days, limit)
    return _noted(out)


@server.tool(annotations=READ)
async def replay_day(region: str, day: date, hazard: Literal["flood", "landslide"] = "flood",
                     limit: int = 50) -> dict:  # fmt: skip
    """Read only: one replayed day's yellow-and-up cells (highest level first) and its counts."""
    out = await get(f"/v1/regions/{region}/replay", day=day.isoformat(), hazard=hazard)
    rank = {"red": 3, "orange": 2, "yellow": 1}
    cells = [f["properties"] for f in out.pop("features", [])]
    cells.sort(key=lambda c: (-rank.get(c.get("severity"), 0), -(c.get("rain_mm") or 0)))
    out.pop("type", None)
    out["cells"], out["truncated"] = _rows(cells, limit)
    return _noted(out)


@server.tool(annotations=WRITE)
def run_replay(region: str, issued_at: datetime,
               mode: Literal["forecast", "observed_as_forecast"] = "forecast") -> dict:  # fmt: skip
    """WRITES to the replay database: run the Stage 29a time machine for a region as if it were
    `issued_at` (with a time zone, e.g. 2025-08-19T00:00+05:30) and store the run. `forecast`
    uses only a forecast issued by then; `observed_as_forecast` uses measured rain as a perfect
    forecast. Re-running the same time replaces the same run. Output is TEST: it never feeds a
    model, an alert or the live tables. No synthetic (scaled or shifted) runs from here."""
    import regions
    from replay import db, run

    if region not in regions.names():
        raise ToolError(f"unknown region {region!r}; choose from {regions.names()}")
    if issued_at.tzinfo is None:
        raise ToolError("issued_at needs a time zone, e.g. 2025-08-19T00:00+05:30")
    if issued_at > datetime.now(issued_at.tzinfo):
        raise ToolError("issued_at is in the future: a replay looks back, it does not forecast")
    db.init()
    try:
        info = run.replay(regions.load(region), issued_at, mode=mode)
    except run.NoForecast as e:
        raise ToolError(f"no forecast was held by then: {e}") from e
    return _noted({"test": True, "region": region, "issued_at": issued_at.isoformat(),
                   "mode": mode, **info})  # fmt: skip


def main() -> None:
    server.run("stdio")

"""Stage 42: the MCP server reads through the public API, writes only replays, and has no alert
tool (decision 3, 2026-12-01; stdio only, 2026-12-08)."""

import ast
import asyncio
import json
import sys
from pathlib import Path

import pytest
from mcp import Client
from mcp.client.stdio import StdioServerParameters

from mcp_server import server as srv

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "mcp_server" / "server.py").read_text(encoding="utf-8")
READ_TOOLS = {
    "list_regions", "region_overview", "cell_at", "mumbai_point_risk", "mumbai_ward_risk",
    "mumbai_alerts", "safe_places", "shelter_gaps", "cell_safe_places", "walking_routes",
    "route_pack_info", "glacial_lakes", "lake_burst_whatif", "replay_summary", "replay_day",
}  # fmt: skip


def run(coro):
    return asyncio.run(coro)


async def _tools():
    return {t.name: t for t in await srv.server.list_tools()}


async def _call(name, args):
    async with Client(srv.server) as client:
        return await client.call_tool(name, args)


def _db_ready() -> bool:
    try:
        return not run(_call("list_regions", {})).is_error
    except Exception:  # noqa: BLE001
        return False


needs_db = pytest.mark.skipif(not _db_ready(), reason="database with built packs not running")


def test_tool_set_and_hints():
    tools = run(_tools())
    assert set(tools) == READ_TOOLS | {"run_replay"}
    for name, t in tools.items():
        a = t.annotations
        assert a.destructive_hint is False and a.open_world_hint is False, name
        assert a.read_only_hint is (name != "run_replay"), name
        assert t.description, name


def test_no_alert_actions_anywhere():
    for name in run(_tools()):
        assert not any(w in name for w in ("approve", "send", "cancel", "issue", "promote")), name
    tree = ast.parse(SOURCE)
    mods = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    mods |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    banned = ("alerts", "console", "delivery", "feedback", "reports")
    assert not [m for m in mods if m.split(".")[0] in banned]
    for word in ("secrets", ".pem", "SIGNING_KEY", "ALERTS_LIVE", "TOTP"):
        assert word not in SOURCE
    # The API is reached with GET only.
    assert "client.get(" in SOURCE
    for verb in (".post(", ".put(", ".patch(", ".delete(", ".request("):
        assert verb not in SOURCE
    assert (
        "Nothing here can approve, send or cancel an alert" in srv.INSTRUCTIONS
        and "TEST" in srv.NOTE
    )


def test_replay_is_written_only_by_run_replay():
    """Only run_replay imports replay (to run and store a TEST replay); the read tools see replay
    results only through the API's GET routes, like the map."""
    tree = ast.parse(SOURCE)
    owners = []
    for fn in ast.walk(tree):
        if isinstance(fn, ast.FunctionDef | ast.AsyncFunctionDef):
            for n in ast.walk(fn):
                if isinstance(n, ast.ImportFrom) and n.module == "replay":
                    owners.append(fn.name)
    assert owners == ["run_replay"]
    top = [n for n in tree.body if isinstance(n, ast.Import | ast.ImportFrom)]
    assert not any(getattr(n, "module", "") == "replay" for n in top)
    assert "regions_view" not in SOURCE and "event_replays" not in SOURCE


def test_run_replay_refuses_bad_times():
    r = run(_call("run_replay", {"region": "mumbai", "issued_at": "2099-01-01T00:00+05:30"}))
    assert r.is_error and "future" in r.content[0].text
    r = run(_call("run_replay", {"region": "mumbai", "issued_at": "2025-08-19T00:00"}))
    assert r.is_error and "time zone" in r.content[0].text
    r = run(_call("run_replay", {"region": "atlantis", "issued_at": "2025-08-19T00:00+05:30"}))
    assert r.is_error and "unknown region" in r.content[0].text


@needs_db
def test_read_tools_match_the_api_and_carry_the_note():
    r = run(_call("region_overview", {"region": "mumbai"}))
    body = json.loads(r.content[0].text)
    assert not r.is_error and body["test"] is True and "TEST" in body["hazardlens_note"]
    from fastapi.testclient import TestClient

    from api.main import app

    api = TestClient(app).get("/v1/regions/mumbai/command").json()
    assert body["people"] == api["people"] and body["safe_places"] == api["safe_places"]
    bad = run(_call("safe_places", {"region": "atlantis"}))
    assert bad.is_error and "unknown region" in bad.content[0].text


@needs_db
def test_trimmed_outputs_stay_small_and_ordered():
    lakes = json.loads(
        run(_call("glacial_lakes", {"region": "sikkim", "limit": 3})).content[0].text
    )
    assert len(lakes["lakes"]) == 3 and lakes["truncated"] is True
    p3 = [x["people_3h"] for x in lakes["lakes"]]
    assert p3 == sorted(p3, reverse=True)
    w = json.loads(run(_call("lake_burst_whatif", {"region": "sikkim",
                                                   "gl_id": lakes["lakes"][0]["gl_id"],
                                                   "limit": 5})).content[0].text)  # fmt: skip
    assert w["people_within_3h"] == pytest.approx(p3[0], abs=w["cell_count"])
    assert "features" not in w and len(w["cells"]) <= 5
    cell = json.loads(run(_call("cell_at", {"region": "mumbai", "lat": 19.07, "lon": 72.88}))
                      .content[0].text)["cell_id"]  # fmt: skip
    args = {"region": "mumbai", "cell_id": cell, "profile": "flood"}
    routes = json.loads(run(_call("walking_routes", args)).content[0].text)
    assert routes["routes"] and all("line" not in x and x["points"] > 1 for x in routes["routes"])


@needs_db
def test_run_replay_stores_a_test_run_idempotently():
    args = {"region": "mumbai", "issued_at": "2025-08-19T00:00+05:30"}
    first = json.loads(run(_call("run_replay", args)).content[0].text)
    again = json.loads(run(_call("run_replay", args)).content[0].text)
    assert first["test"] is True and first["run_id"] == again["run_id"]
    assert first["cells"] == again["cells"]


def test_stdio_handshake():
    """The real entry point: `python -m mcp_server` speaks MCP on stdin/stdout."""
    params = StdioServerParameters(command=sys.executable, args=["-m", "mcp_server"], cwd=str(ROOT))

    async def go():
        async with Client(params, read_timeout_seconds=60) as client:
            return [t.name for t in (await client.list_tools()).tools]

    assert set(run(go())) == READ_TOOLS | {"run_replay"}

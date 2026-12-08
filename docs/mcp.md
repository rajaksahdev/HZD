# MCP server (Stage 42)

`mcp_server/` lets an AI assistant such as Claude Desktop or Claude Code ask HazardLens
questions through the Model Context Protocol.
- **Transport:** stdio only (decided 2026-12-08). There is no network port, so no login is
  needed. It runs on this PC, with the user's own database.
- **Library:** the official Python SDK, `mcp` 2.3.0 (`MCPServer`).

```bash
python -m mcp_server                       # from the repo root
python "D:/sahdev works/HZD/HZD/hazardlens/mcp_server"   # from anywhere (clients start it elsewhere)
claude mcp add hazardlens -- "D:/sahdev works/HZD/HZD/hazardlens/.venv/Scripts/python.exe" "D:/sahdev works/HZD/HZD/hazardlens/mcp_server"
```

For Claude Desktop (`claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "hazardlens": {
      "command": "D:/sahdev works/HZD/HZD/hazardlens/.venv/Scripts/python.exe",
      "args": ["D:/sahdev works/HZD/HZD/hazardlens/mcp_server"]
    }
  }
}
```

The database must be running (`docker compose up -d db redis`).

## Tools

**Read tools.** All are `readOnlyHint: true` and call the API's own GET routes in-process, so
they return what the map shows. Long lists are cut to `limit` (at most 200), with
`truncated: true` when rows were dropped.

| Tool | API under it |
|---|---|
| `list_regions` | `/v1/regions` |
| `region_overview(region)` | `/v1/regions/{r}/command` (Stage 41) |
| `cell_at(region, lat, lon)` | `/v1/regions/{r}/cell` |
| `mumbai_point_risk(lat, lon, hazard)`, `mumbai_ward_risk(ward_id, hazard)` | `/v1/risk`, `/v1/wards/{w}/risk` |
| `mumbai_alerts(hazard, ward_id)` | `/v1/alerts` and `/v1/official-alerts`, side by side |
| `safe_places`, `shelter_gaps`, `cell_safe_places` | Stage 34 routes |
| `walking_routes(region, cell_id, profile, with_geometry)` | Stage 35 routes. The point count replaces the line unless asked |
| `route_pack_info(region)` | `/v1/regions/{r}/route-pack/info` |
| `glacial_lakes(region)`, `lake_burst_whatif(region, gl_id)` | Stage 32b, through the Stage 41 routes |
| `replay_summary(region)`, `replay_day(region, day, hazard)` | `/v1/regions/{r}/events`, `/replay` (non-synthetic runs only) |

**The one write tool:** `run_replay(region, issued_at, mode)` has `readOnlyHint: false`. It
runs the Stage 29a time machine and stores the run in the separate replay database
(`hazardlens_replay`).
- **What it refuses:** an issue time without a time zone, a time in the future, an unknown
  region, and synthetic options (scale and shift stay on the command line).
- **Same input, same run:** the same input replaces the same run, so the tool is idempotent.
- **TEST only:** the output is TEST and never feeds a model, an alert or the live tables.

## What it cannot do (decision 3, 2026-12-01)

- No tool approves, sends, cancels, issues or promotes anything. Those need an operator's
  password and a fresh second factor in the console.
- `mcp_server` imports nothing from `alerts`, `console`, `delivery`, `feedback` or `reports`. It
  reads no key, and it talks to the API with GET only.
- Every answer carries `hazardlens_note`: the results are TEST decision support, and official
  warnings come from IMD, NDMA, the state and NDRRMA. The server's instructions tell the
  assistant never to present a result as a warning or an evacuation order.

`tests/test_mcp_server.py` (8 tests) checks all of the above:
- the tool set and the hints;
- the banned imports, words and verbs;
- that only `run_replay` touches `replay`;
- the refusals;
- that answers equal the API's;
- that the trimmed outputs stay small;
- that a replay run is idempotent;
- a real stdio handshake with `python -m mcp_server`.

# Stage 42: Read-only MCP server

Date: 2026-12-08 · Status: done, committed 2026-12-08

**Plan accepted on 2026-12-08:**
- **Transport:** stdio only.
- **Tools:** read tools over the API, plus one replay run tool marked `readOnlyHint: false`
  (decision 3, 2026-12-01).
- **No alert actions.**

## What was found while building

- **New major version.** `mcp` is now 2.3.0. FastMCP was renamed `MCPServer`, and the
  annotations are read as snake_case attributes. On the wire they are still `readOnlyHint`
  and so on.
- **Errors.** A plain exception from a tool turns into a generic "unexpected error". The SDK's
  `ToolError` passes the API's message on, for example "unknown region".
- **Logging.** httpx logs every request. stdout is the protocol, so the logger is set to
  WARNING.
- **Start folder.** MCP clients often start a server in another folder. `mcp_server/__main__.py`
  puts the repo root on the path. A run from `C:\` was checked.

## What changed

- **`mcp_server/`:** `server.py` (16 tools) and `__main__.py`.
- **`tests/test_mcp_server.py`:** 8 tests, including a real stdio handshake.
- **Requirements:** `mcp==2.3.0` in `requirements.txt`; the lock gains mcp and 7 dependencies.
- **Docs:** `docs/mcp.md`, README, CLAUDE.md, ROADMAP row 42.

## Limits

- **stdio only:** for clients on this PC. A remote server would need authentication first.
- **The replay run tool needs held rain data:** without it, it reports "no forecast was held".
- **Mumbai only:** the risk tools cover only Mumbai, because the hill packs have no live
  forecast yet.

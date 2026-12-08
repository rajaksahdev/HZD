"""`python -m mcp_server` from the repo, or `python <repo>/mcp_server` from anywhere (MCP clients
often start servers in another folder): the repo root goes on the path first."""

import sys
from pathlib import Path

ROOT = str(Path(__file__).resolve().parent.parent)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from mcp_server.server import main  # noqa: E402

main()

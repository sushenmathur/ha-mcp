# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "mcp>=1.12,<2",
#     "httpx>=0.27,<1",
#     "websockets>=14,<17",
#     "pyyaml>=6,<7",
# ]
# ///
"""Entry point for the Home Assistant MCP server (stdio). Launched by Claude Code via
`uv run --script`, which installs the dependencies above into a cached environment."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ha_mcp.server import create_server  # noqa: E402

if __name__ == "__main__":
    create_server().run()  # stdio transport

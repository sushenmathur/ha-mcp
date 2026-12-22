# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "mcp>=1.12,<2",
#     "httpx>=0.27,<1",
#     "websockets>=14,<17",
#     "pyyaml>=6,<7",
# ]
# ///
"""Entry point for the Home Assistant MCP server.

MCP_TRANSPORT=http (the add-on default) serves streamable HTTP at /mcp on MCP_PORT, protected
by MCP_API_KEY. MCP_TRANSPORT=stdio (default outside the add-on) talks over stdin/stdout.
"""

import anyio
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ha_mcp.config import ConfigError, ServerSettings, Settings  # noqa: E402
from ha_mcp.server import create_server  # noqa: E402


def main() -> None:
    try:
        srv = ServerSettings.from_env()
        settings = Settings.from_env()
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        sys.exit(2)

    logging.basicConfig(level=srv.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    mcp = create_server(settings=settings, server_settings=srv)

    if srv.transport == "http":
        from ha_mcp.http_app import serve

        mode = "Supervisor proxy" if settings.via_supervisor else settings.url
        logging.getLogger("ha_mcp").warning(
            "Home Assistant MCP server listening on %s:%s/mcp (Home Assistant via %s; confirmation %s)",
            srv.host, srv.port, mode, "on" if srv.require_confirmation else "OFF",
        )
        anyio.run(serve, mcp, srv)
    else:
        mcp.run()


if __name__ == "__main__":
    main()

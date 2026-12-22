"""Streamable-HTTP transport with API-key authentication, for running as a remote server.

Every request except GET /health must carry ``Authorization: Bearer <MCP_API_KEY>``.
Put Cloudflare Access in front of it as well; the key is a second, independent lock.
"""

from __future__ import annotations

import hmac
import json
import logging

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings

from .config import ServerSettings

log = logging.getLogger("ha_mcp.http")


class APIKeyMiddleware:
    def __init__(self, app, api_key: str):
        self.app = app
        self._expected = f"Bearer {api_key}".encode()

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        if scope["path"] == "/health" and scope["method"] == "GET":
            return await _json(send, 200, {"status": "ok"})
        supplied = dict(scope["headers"]).get(b"authorization", b"")
        if not hmac.compare_digest(supplied, self._expected):
            client = (scope.get("client") or ("?",))[0]
            log.warning("Rejected request without a valid API key from %s", client)
            return await _json(send, 401, {"error": "invalid or missing API key"},
                               {b"www-authenticate": b"Bearer"})
        return await self.app(scope, receive, send)


async def _json(send, status: int, body: dict, extra: dict | None = None) -> None:
    payload = json.dumps(body).encode()
    headers = [(b"content-type", b"application/json"), (b"content-length", str(len(payload)).encode())]
    headers += list((extra or {}).items())
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": payload})


def build_app(mcp: FastMCP, settings: ServerSettings):
    """ASGI app: the MCP endpoint at /mcp, protected by the API key."""
    # Host/Origin checks protect unauthenticated local servers from DNS rebinding. This server
    # sits behind Cloudflare with its own bearer key, so the public hostname must be accepted.
    mcp.settings.transport_security = TransportSecuritySettings(enable_dns_rebinding_protection=False)
    mcp.settings.streamable_http_path = "/mcp"
    return APIKeyMiddleware(mcp.streamable_http_app(), settings.api_key)


async def serve(mcp: FastMCP, settings: ServerSettings) -> None:
    import uvicorn

    app = build_app(mcp, settings)
    config = uvicorn.Config(
        app,
        host=settings.host,
        port=settings.port,
        log_level=settings.log_level.lower(),
        proxy_headers=True,
        forwarded_allow_ips="*",
        lifespan="on",
    )
    await uvicorn.Server(config).serve()

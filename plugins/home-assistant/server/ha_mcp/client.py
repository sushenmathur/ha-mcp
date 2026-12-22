"""Thin async client for the Home Assistant REST and WebSocket APIs.

All traffic carries the Cloudflare Access service-token headers when configured, so the
same client works directly on a LAN or through a Cloudflare Tunnel protected by Access.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
from websockets.asyncio.client import connect as ws_connect
from websockets.exceptions import InvalidStatus, WebSocketException

from .config import Settings


class HAError(RuntimeError):
    """A readable error from Home Assistant or the Cloudflare edge in front of it."""


class NotFound(HAError):
    pass


def _cloudflare_hint(response: httpx.Response) -> str | None:
    location = response.headers.get("location", "")
    content_type = response.headers.get("content-type", "")
    if "cloudflareaccess.com" in location or "/cdn-cgi/access/" in location:
        return (
            "Cloudflare Access redirected to its login page. Check the service token "
            "(client ID and secret) and that the Access application has a 'Service Auth' policy "
            "that includes it."
        )
    if response.status_code in (401, 403) and "text/html" in content_type:
        return (
            "Cloudflare blocked the request before it reached Home Assistant (HTML "
            f"{response.status_code}). Check the Access policy, WAF rules and Bot Fight Mode."
        )
    if response.status_code in (502, 503, 504, 520, 521, 522, 523, 524, 530):
        return (
            f"Cloudflare could not reach Home Assistant (HTTP {response.status_code}). "
            "Check that the cloudflared tunnel and Home Assistant are running."
        )
    return None


class HAClient:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self.settings = settings
        headers = {
            **settings.base_headers(),
            "Authorization": f"Bearer {settings.token}",
            "Content-Type": "application/json",
            "User-Agent": "claude-code-home-assistant-plugin",
        }
        self._http = httpx.AsyncClient(
            base_url=settings.url,
            headers=headers,
            timeout=settings.timeout,
            verify=settings.verify_ssl,
            follow_redirects=False,
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    # ------------------------------------------------------------------ REST

    async def request(self, method: str, path: str, **kwargs: Any) -> Any:
        try:
            response = await self._http.request(method, path, **kwargs)
        except httpx.TimeoutException as exc:
            raise HAError(f"Timed out calling Home Assistant ({method} {path}).") from exc
        except httpx.HTTPError as exc:
            raise HAError(f"Could not connect to Home Assistant: {exc.__class__.__name__}: {exc}") from exc

        hint = _cloudflare_hint(response)
        if hint:
            raise HAError(hint)
        if response.status_code == 401:
            raise HAError("Home Assistant rejected the access token (401). Create a new long-lived token.")
        if response.status_code == 404:
            raise NotFound(f"Not found: {method} {path}")
        if response.is_redirect:
            raise HAError(f"Unexpected redirect to {response.headers.get('location')}")
        if response.status_code >= 400:
            detail = response.text.strip()
            try:
                body = response.json()
                detail = body.get("message", detail) if isinstance(body, dict) else detail
            except ValueError:
                pass
            raise HAError(f"Home Assistant returned HTTP {response.status_code}: {detail[:500]}")

        if not response.content:
            return None
        if "application/json" in response.headers.get("content-type", ""):
            return response.json()
        return response.text

    async def get(self, path: str, **kwargs: Any) -> Any:
        return await self.request("GET", path, **kwargs)

    async def post(self, path: str, payload: Any = None, **kwargs: Any) -> Any:
        if payload is not None:
            kwargs["content"] = json.dumps(payload)
        return await self.request("POST", path, **kwargs)

    async def delete(self, path: str) -> Any:
        return await self.request("DELETE", path)

    # ------------------------------------------------------------- WebSocket

    async def ws(self, *commands: dict[str, Any]) -> list[Any]:
        """Run one or more WebSocket commands on a single connection, returning each result."""
        try:
            async with ws_connect(
                self.settings.ws_url,
                additional_headers=self.settings.base_headers(),
                max_size=None,
                open_timeout=self.settings.timeout,
                ssl=None if self.settings.ws_url.startswith("ws://") else self._ssl_context(),
            ) as sock:
                first = json.loads(await sock.recv())
                if first.get("type") != "auth_required":
                    raise HAError(f"Unexpected WebSocket greeting: {first.get('type')}")
                await sock.send(json.dumps({"type": "auth", "access_token": self.settings.token}))
                auth = json.loads(await sock.recv())
                if auth.get("type") != "auth_ok":
                    raise HAError("Home Assistant rejected the access token on the WebSocket API.")

                results: list[Any] = []
                for msg_id, command in enumerate(commands, start=1):
                    await sock.send(json.dumps({**command, "id": msg_id}))
                    while True:
                        reply = json.loads(await sock.recv())
                        if reply.get("id") == msg_id and reply.get("type") == "result":
                            break
                    if not reply.get("success"):
                        error = reply.get("error") or {}
                        raise HAError(
                            f"WebSocket command {command.get('type')} failed: "
                            f"{error.get('code', 'error')}: {error.get('message', '')}"
                        )
                    results.append(reply.get("result"))
                return results
        except InvalidStatus as exc:
            status = exc.response.status_code
            location = exc.response.headers.get("location", "") or ""
            if "cloudflareaccess.com" in location or status in (302, 403):
                raise HAError(
                    f"Cloudflare refused the WebSocket connection (HTTP {status}). Check the Access "
                    "service token and that WebSockets are enabled for the zone."
                ) from exc
            raise HAError(f"WebSocket connection refused (HTTP {status}).") from exc
        except (OSError, WebSocketException, TimeoutError) as exc:
            raise HAError(f"WebSocket error: {exc.__class__.__name__}: {exc}") from exc

    def _ssl_context(self):
        import ssl

        if self.settings.verify_ssl:
            return ssl.create_default_context()
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx

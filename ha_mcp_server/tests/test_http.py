"""End-to-end over real HTTP: uvicorn + streamable HTTP + API key + elicitation."""

import asyncio
import json
import socket

import httpx
import pytest
import uvicorn
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
from mcp.types import ElicitResult

from ha_mcp.config import ServerSettings
from ha_mcp.http_app import build_app
from ha_mcp.server import create_server

API_KEY = "k" * 43


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
async def http_server(env):
    _, fake, store = env
    srv = ServerSettings(transport="http", host="127.0.0.1", port=_free_port(), api_key=API_KEY)
    # Reuse the fake HA client from the `env` fixture.
    mcp = create_server(client=env[0]._fake_client, store=store, server_settings=srv)
    server = uvicorn.Server(uvicorn.Config(build_app(mcp, srv), host=srv.host, port=srv.port,
                                           log_level="warning", lifespan="on"))
    task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.02)
    yield f"http://127.0.0.1:{srv.port}", fake
    server.should_exit = True
    await task


async def test_health_needs_no_key(http_server):
    url, _ = http_server
    async with httpx.AsyncClient() as c:
        r = await c.get(f"{url}/health")
    assert r.status_code == 200 and r.json() == {"status": "ok"}


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong"}, {"Authorization": API_KEY}])
async def test_mcp_rejects_missing_or_wrong_key(http_server, headers):
    url, _ = http_server
    async with httpx.AsyncClient() as c:
        r = await c.post(f"{url}/mcp", headers={**headers, "Host": "ha-mcp.example.com"},
                         json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert r.status_code == 401


async def test_full_flow_over_http_with_confirmation(http_server):
    url, fake = http_server
    asked = []

    async def on_elicit(context, params):
        asked.append(params.message)
        return ElicitResult(action="accept", content={"approve": True})

    headers = {"Authorization": f"Bearer {API_KEY}", "CF-Access-Client-Id": "ignored-by-server"}
    async with streamablehttp_client(f"{url}/mcp", headers=headers) as (read, write, _):
        async with ClientSession(read, write, elicitation_callback=on_elicit) as session:
            await session.initialize()
            tools = {t.name for t in (await session.list_tools()).tools}
            assert {"ha_status", "ha_apply_change", "ha_plan_entity_update"} <= tools

            raw = (await session.call_tool("ha_plan_entity_update",
                                            {"entity_id": "light.porch", "name": "Front porch"}))
            assert not raw.isError, raw.content
            plan = json.loads(raw.content[0].text)
            assert fake.registry["light.porch"]["name"] is None
            result = await session.call_tool("ha_apply_change", {"change_id": plan["change_id"]})
            assert not result.isError, result.content
            assert json.loads(result.content[0].text)["applied"] is True

    assert len(asked) == 1 and "Front porch" in asked[0]
    assert fake.registry["light.porch"]["name"] == "Front porch"

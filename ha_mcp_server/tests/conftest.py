"""A small in-memory fake of Home Assistant's REST and WebSocket APIs."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from mcp.server.fastmcp.exceptions import ToolError
from mcp.shared.memory import create_connected_server_and_client_session
from mcp.types import ElicitResult
from websockets.asyncio.server import serve

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from ha_mcp.changes import ChangeStore  # noqa: E402
from ha_mcp.client import HAClient  # noqa: E402
from ha_mcp.config import Settings  # noqa: E402
from ha_mcp.server import create_server  # noqa: E402

TOKEN = "test-token"
CF_ID, CF_SECRET = "cf-id.access", "cf-secret"


class FakeHA:
    def __init__(self):
        self.automations = {
            "porch_light": {
                "id": "porch_light",
                "alias": "Porch light at sunset",
                "triggers": [{"trigger": "sun", "event": "sunset"}],
                "actions": [{"action": "light.turn_on", "target": {"entity_id": "light.porch"}}],
                "mode": "single",
            }
        }
        self.states = [
            {"entity_id": "light.porch", "state": "off", "attributes": {"friendly_name": "Porch"}},
            {"entity_id": "binary_sensor.hall_motion", "state": "off", "attributes": {"friendly_name": "Hall motion"}},
            {"entity_id": "automation.porch_light", "state": "on",
             "attributes": {"friendly_name": "Porch light at sunset", "id": "porch_light"}},
        ]
        self.registry = {
            "light.porch": {"entity_id": "light.porch", "name": None, "icon": None, "area_id": None,
                            "device_id": "dev1", "disabled_by": None, "hidden_by": None, "platform": "hue"},
            "binary_sensor.hall_motion": {"entity_id": "binary_sensor.hall_motion", "name": None, "icon": None,
                                          "area_id": "hallway", "device_id": None, "disabled_by": None,
                                          "hidden_by": None, "platform": "zha"},
        }
        self.areas = [{"area_id": "hallway", "name": "Hallway"}, {"area_id": "porch", "name": "Porch"}]
        self.devices = [{"id": "dev1", "name": "Hue bulb", "name_by_user": None, "area_id": "porch"}]
        self.service_calls: list[tuple[str, str, dict]] = []
        self.seen_headers: list[dict] = []
        self.elicit: tuple[str, bool] | None = ("accept", True)
        self.elicit_messages: list[str] = []

    # ------------------------------------------------------------- REST
    def handle(self, request: httpx.Request) -> httpx.Response:
        self.seen_headers.append(dict(request.headers))
        if request.headers.get("authorization") != f"Bearer {TOKEN}":
            return httpx.Response(401, json={"message": "Unauthorized"})
        path, method = request.url.path, request.method
        body = json.loads(request.content) if request.content else None

        if path == "/api/config":
            return httpx.Response(200, json={"version": "2026.12.1", "location_name": "Home",
                                             "time_zone": "Australia/Brisbane", "components": ["a", "b"]})
        if path == "/api/states":
            return httpx.Response(200, json=self.states)
        if path.startswith("/api/states/"):
            eid = path.rsplit("/", 1)[1]
            for s in self.states:
                if s["entity_id"] == eid:
                    return httpx.Response(200, json=s)
            return httpx.Response(404, json={"message": "Entity not found."})
        if path == "/api/services":
            return httpx.Response(200, json=[
                {"domain": "light", "services": {"turn_on": {}, "turn_off": {}}},
                {"domain": "lock", "services": {"unlock": {}}},
                {"domain": "automation", "services": {"trigger": {}, "turn_off": {}}},
            ])
        if path.startswith("/api/services/"):
            _, _, _, domain, service = path.split("/")
            self.service_calls.append((domain, service, body))
            return httpx.Response(200, json=[{"entity_id": body.get("entity_id"), "state": "on"}])
        if path.startswith("/api/config/automation/config/"):
            aid = path.rsplit("/", 1)[1]
            if method == "GET":
                if aid not in self.automations:
                    return httpx.Response(404, json={"message": "Resource not found"})
                return httpx.Response(200, json=self.automations[aid])
            if method == "POST":
                self.automations[aid] = body
                return httpx.Response(200, json={"result": "ok"})
            if method == "DELETE":
                self.automations.pop(aid, None)
                return httpx.Response(200, json={"result": "ok"})
        return httpx.Response(404, json={"message": "Not found"})

    # -------------------------------------------------------- WebSocket
    async def ws_handler(self, sock):
        self.seen_headers.append(dict(sock.request.headers))
        await sock.send(json.dumps({"type": "auth_required"}))
        auth = json.loads(await sock.recv())
        if auth.get("access_token") != TOKEN:
            await sock.send(json.dumps({"type": "auth_invalid"}))
            return
        await sock.send(json.dumps({"type": "auth_ok"}))
        async for raw in sock:
            msg = json.loads(raw)
            ok, result, error = True, None, None
            t = msg["type"]
            if t == "config/entity_registry/list":
                result = list(self.registry.values())
            elif t == "config/area_registry/list":
                result = self.areas
            elif t == "config/device_registry/list":
                result = self.devices
            elif t == "config/entity_registry/get":
                result = self.registry.get(msg["entity_id"])
                if result is None:
                    ok, error = False, {"code": "not_found", "message": "Entity not found"}
            elif t == "config/entity_registry/update":
                entry = dict(self.registry.pop(msg["entity_id"]))
                for k, v in msg.items():
                    if k in ("id", "type", "entity_id"):
                        continue
                    entry["entity_id" if k == "new_entity_id" else k] = v
                self.registry[entry["entity_id"]] = entry
                result = {"entity_entry": entry}
            else:
                ok, error = False, {"code": "unknown_command", "message": t}
            reply = {"id": msg["id"], "type": "result", "success": ok}
            reply["result" if ok else "error"] = result if ok else error
            await sock.send(json.dumps(reply))


@pytest.fixture
def fake():
    return FakeHA()


@pytest_asyncio.fixture
async def env(fake):
    async with serve(fake.ws_handler, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        settings = Settings(url=f"http://127.0.0.1:{port}", token=TOKEN,
                            cf_client_id=CF_ID, cf_client_secret=CF_SECRET)
        client = HAClient(settings, transport=httpx.MockTransport(fake.handle))
        store = ChangeStore()
        mcp = create_server(settings=settings, client=client, store=store)
        mcp._fake = fake
        mcp._fake_client = client
        yield mcp, fake, store
        await client.aclose()


async def _elicit(fake, context, params):
    fake.elicit_messages.append(params.message)
    action, approve = fake.elicit
    if action == "accept":
        return ElicitResult(action="accept", content={"approve": approve})
    return ElicitResult(action=action)


async def call(mcp, _tool: str, /, **args):
    """Call a tool through a real MCP client session (in memory) and return its result.

    The client answers confirmation dialogs according to ``mcp._fake.elicit``; set
    ``mcp._fake.elicit = None`` to simulate a client without elicitation support.
    """
    fake = mcp._fake
    callback = None if fake.elicit is None else (lambda ctx, params: _elicit(fake, ctx, params))
    async with create_connected_server_and_client_session(mcp, elicitation_callback=callback) as session:
        result = await session.call_tool(_tool, args)
    text = result.content[0].text if result.content else ""
    if result.isError:
        raise ToolError(text)
    structured = result.structuredContent
    if structured is not None:
        # Non-dict returns are wrapped as {"result": value}.
        return structured["result"] if set(structured) == {"result"} else structured
    try:
        return json.loads(text)
    except ValueError:
        return text

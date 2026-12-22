from pathlib import Path

import pytest
from mcp.server.fastmcp.exceptions import ToolError

from conftest import CF_ID, CF_SECRET, call
from ha_mcp.automation import AutomationConfigError, normalise
from ha_mcp.changes import ChangeError, ChangeStore
from ha_mcp.config import ConfigError, ServerSettings, Settings


NEW_AUTOMATION = """
alias: Hallway motion light
description: Turn the porch light on when hall motion is detected after dark
triggers:
  - trigger: state
    entity_id: binary_sensor.hall_motion
    to: "on"
conditions:
  - condition: sun
    after: sunset
actions:
  - action: light.turn_on
    target:
      entity_id: light.porch
mode: restart
"""


# ------------------------------------------------------------------ settings

def test_settings_require_url_and_token(tmp_path):
    with pytest.raises(ConfigError, match="HA_URL, HA_TOKEN"):
        Settings.from_env({}, options_path=tmp_path / "none.json")


def test_settings_treat_unexpanded_placeholder_as_unset():
    with pytest.raises(ConfigError, match="HA_TOKEN"):
        Settings.from_env({"HA_URL": "https://ha.example.com", "HA_TOKEN": "${user_config.ha_token}"},
                          options_path=Path("/nonexistent"))


def test_settings_need_both_cloudflare_values():
    with pytest.raises(ConfigError, match="both"):
        Settings.from_env({"HA_URL": "https://ha.example.com", "HA_TOKEN": "t", "CF_ACCESS_CLIENT_ID": "x"})


def test_settings_build_ws_url_and_headers():
    s = Settings.from_env({"HA_URL": "https://ha.example.com/", "HA_TOKEN": "t",
                           "CF_ACCESS_CLIENT_ID": "id", "CF_ACCESS_CLIENT_SECRET": "sec"})
    assert s.ws_url == "wss://ha.example.com/api/websocket"
    assert s.base_headers() == {"CF-Access-Client-Id": "id", "CF-Access-Client-Secret": "sec"}
    assert "sec" not in repr(s) and "'t'" not in repr(s)


# ---------------------------------------------------------------- automation

def test_normalise_converts_legacy_keys_and_orders():
    cfg, warnings = normalise(
        {"alias": "A", "trigger": {"platform": "sun", "event": "sunset"}, "action": [{"action": "x.y"}]},
        "a_1",
    )
    assert list(cfg)[:2] == ["id", "alias"]
    assert cfg["triggers"] == [{"platform": "sun", "event": "sunset"}]
    assert "trigger" not in cfg and "action" not in cfg
    assert any("platform" in w for w in warnings)


@pytest.mark.parametrize("bad, msg", [
    ({"triggers": [{}], "actions": [{}]}, "alias"),
    ({"alias": "A", "actions": [{}]}, "trigger"),
    ({"alias": "A", "triggers": [{}]}, "action"),
    ({"alias": "A", "triggers": [{}], "actions": [{}], "mode": "sometimes"}, "mode"),
    ({"alias": "A", "trigger": [{}], "triggers": [{}], "actions": [{}]}, "not both"),
])
def test_normalise_rejects_bad_configs(bad, msg):
    with pytest.raises(AutomationConfigError, match=msg):
        normalise(bad, "x")


def test_normalise_rejects_bad_id():
    with pytest.raises(AutomationConfigError, match="automation_id"):
        normalise({"alias": "A", "triggers": [{}], "actions": [{}]}, "bad id!")


# ------------------------------------------------------------------- reading

async def test_status_and_cloudflare_headers_sent(env):
    mcp, fake, _ = env
    status = await call(mcp, "ha_status")
    assert status["version"] == "2026.12.1" and status["via_cloudflare_access"] is True
    headers = fake.seen_headers[-1]
    assert headers["cf-access-client-id"] == CF_ID and headers["cf-access-client-secret"] == CF_SECRET


async def test_websocket_sends_cloudflare_headers(env):
    mcp, fake, _ = env
    await call(mcp, "ha_list_areas")
    ws_headers = {k.lower(): v for k, v in fake.seen_headers[-1].items()}
    assert ws_headers["cf-access-client-id"] == CF_ID


async def test_search_entities_resolves_area_through_device(env):
    mcp, _, _ = env
    result = await call(mcp, "ha_search_entities", area="porch")
    assert [e["entity_id"] for e in result["entities"]] == ["light.porch"]
    assert result["entities"][0]["device"] == "Hue bulb"


async def test_list_and_get_automation_by_entity_id(env):
    mcp, _, _ = env
    autos = await call(mcp, "ha_list_automations")
    assert autos[0]["automation_id"] == "porch_light"
    got = await call(mcp, "ha_get_automation", automation="automation.porch_light")
    assert "Porch light at sunset" in got["yaml"]


# ------------------------------------------------------ plan / apply safety

async def test_plan_does_not_write_until_applied(env):
    mcp, fake, _ = env
    plan = await call(mcp, "ha_plan_automation_upsert", config=NEW_AUTOMATION)
    assert plan["automation_id"] == "hallway_motion_light"
    assert plan["change_id"].startswith("chg_")
    assert "+alias: Hallway motion light" in plan["diff"]
    assert "hallway_motion_light" not in fake.automations  # nothing written yet

    applied = await call(mcp, "ha_apply_change", change_id=plan["change_id"])
    assert applied["applied"] is True
    assert fake.automations["hallway_motion_light"]["mode"] == "restart"


async def test_change_is_single_use(env):
    mcp, _, _ = env
    plan = await call(mcp, "ha_plan_automation_upsert", config=NEW_AUTOMATION)
    await call(mcp, "ha_apply_change", change_id=plan["change_id"])
    with pytest.raises(ToolError, match="No pending change"):
        await call(mcp, "ha_apply_change", change_id=plan["change_id"])


async def test_apply_refuses_when_target_changed_since_plan(env):
    mcp, fake, _ = env
    plan = await call(mcp, "ha_plan_automation_upsert",
                      config={"alias": "Porch light at sunset", "triggers": [{"trigger": "sun", "event": "sunset"}],
                              "actions": [{"action": "light.turn_off", "target": {"entity_id": "light.porch"}}]},
                      automation_id="porch_light")
    assert "-- action: light.turn_on" in plan["diff"]
    fake.automations["porch_light"]["alias"] = "Edited in the UI meanwhile"
    with pytest.raises(ToolError, match="changed in Home Assistant"):
        await call(mcp, "ha_apply_change", change_id=plan["change_id"])
    assert fake.automations["porch_light"]["actions"][0]["action"] == "light.turn_on"


async def test_identical_upsert_is_a_no_op(env):
    mcp, fake, store = env
    result = await call(mcp, "ha_plan_automation_upsert", config=dict(fake.automations["porch_light"]),
                        automation_id="porch_light")
    assert result["no_change"] is True and store.list() == []


async def test_delete_automation(env):
    mcp, fake, _ = env
    plan = await call(mcp, "ha_plan_automation_delete", automation="automation.porch_light")
    assert "Deletion is permanent." in plan["warnings"]
    await call(mcp, "ha_apply_change", change_id=plan["change_id"])
    assert "porch_light" not in fake.automations


async def test_entity_update_plan_and_apply(env):
    mcp, fake, _ = env
    plan = await call(mcp, "ha_plan_entity_update", entity_id="light.porch", name="Front porch", area_id="porch")
    assert "+name: Front porch" in plan["diff"]
    assert fake.registry["light.porch"]["name"] is None
    await call(mcp, "ha_apply_change", change_id=plan["change_id"])
    assert fake.registry["light.porch"]["name"] == "Front porch"
    assert fake.registry["light.porch"]["area_id"] == "porch"


async def test_entity_rename_warns_and_rejects_domain_change(env):
    mcp, _, _ = env
    plan = await call(mcp, "ha_plan_entity_update", entity_id="light.porch", new_entity_id="light.front_porch")
    assert any("breaks automations" in w for w in plan["warnings"])
    with pytest.raises(ToolError, match="same domain"):
        await mcp.call_tool("ha_plan_entity_update", {"entity_id": "light.porch", "new_entity_id": "switch.porch"})


async def test_entity_update_rejects_unknown_area(env):
    mcp, _, _ = env
    with pytest.raises(ToolError, match="Unknown area_id"):
        await mcp.call_tool("ha_plan_entity_update", {"entity_id": "light.porch", "area_id": "garage"})


async def test_service_call_is_planned_and_warns_on_high_impact(env):
    mcp, fake, _ = env
    plan = await call(mcp, "ha_plan_service_call", domain="lock", service="unlock",
                      target={"entity_id": "lock.front_door"})
    assert any("physical lock" in w for w in plan["warnings"])
    assert fake.service_calls == []
    await call(mcp, "ha_apply_change", change_id=plan["change_id"])
    assert fake.service_calls == [("lock", "unlock", {"entity_id": "lock.front_door"})]


async def test_unknown_service_rejected(env):
    mcp, _, _ = env
    with pytest.raises(ToolError, match="does not exist"):
        await mcp.call_tool("ha_plan_service_call", {"domain": "light", "service": "explode"})


async def test_cancel_and_list_pending(env):
    mcp, _, _ = env
    plan = await call(mcp, "ha_plan_service_call", domain="light", service="turn_on",
                      target={"entity_id": "light.porch"})
    pending = await call(mcp, "ha_list_pending_changes")
    assert [p["change_id"] for p in pending] == [plan["change_id"]]
    assert (await call(mcp, "ha_cancel_change", change_id=plan["change_id"]))["cancelled"] is True
    assert await call(mcp, "ha_list_pending_changes") == []


async def test_changes_expire():
    now = [1000.0]
    store = ChangeStore(ttl_seconds=60, clock=lambda: now[0])

    async def noop():
        return None

    change = store.add(kind="k", target="t", summary="s", diff="d", base=None, snapshot=noop, execute=noop)
    now[0] += 61
    with pytest.raises(ChangeError, match="expired"):
        await store.apply(change.change_id)


async def test_bad_token_gives_readable_error(env):
    mcp, fake, _ = env
    mcp_client = mcp  # noqa: F841
    from ha_mcp.client import HAClient, HAError
    import httpx

    bad = HAClient(Settings(url="http://x", token="wrong"), transport=httpx.MockTransport(fake.handle))
    with pytest.raises(HAError, match="rejected the access token"):
        await bad.get("/api/config")
    await bad.aclose()


async def test_cloudflare_login_redirect_is_explained():
    import httpx
    from ha_mcp.client import HAClient, HAError

    def handler(request):
        return httpx.Response(302, headers={"location": "https://team.cloudflareaccess.com/cdn-cgi/access/login"})

    c = HAClient(Settings(url="https://ha.example.com", token="t"), transport=httpx.MockTransport(handler))
    with pytest.raises(HAError, match="Cloudflare Access redirected"):
        await c.get("/api/config")
    await c.aclose()


# ------------------------------------------------- add-on and HTTP settings

def test_supervisor_mode_when_running_as_addon(tmp_path):
    opts = tmp_path / "options.json"
    opts.write_text('{"ha_url": "", "ha_token": "", "mcp_api_key": "k"}')
    s = Settings.from_env({"SUPERVISOR_TOKEN": "sup"}, options_path=opts)
    assert s.via_supervisor and s.url == "http://supervisor/core"
    assert s.ws_url == "ws://supervisor/core/websocket"


def test_addon_options_override_supervisor(tmp_path):
    opts = tmp_path / "options.json"
    opts.write_text('{"ha_url": "http://homeassistant:8123", "ha_token": "llat"}')
    s = Settings.from_env({"SUPERVISOR_TOKEN": "sup"}, options_path=opts)
    assert not s.via_supervisor and s.token == "llat"
    assert s.ws_url == "ws://homeassistant:8123/api/websocket"


def test_http_requires_long_api_key(tmp_path):
    none = tmp_path / "none.json"
    with pytest.raises(ConfigError, match="at least 32"):
        ServerSettings.from_env({"MCP_TRANSPORT": "http", "MCP_API_KEY": "short"}, options_path=none)
    srv = ServerSettings.from_env({"MCP_TRANSPORT": "http", "MCP_API_KEY": "x" * 40}, options_path=none)
    assert srv.port == 8099 and srv.require_confirmation is True


def test_confirmation_option_from_addon(tmp_path):
    opts = tmp_path / "options.json"
    opts.write_text('{"require_confirmation": false, "mcp_api_key": "' + "y" * 40 + '"}')
    srv = ServerSettings.from_env({"MCP_TRANSPORT": "http"}, options_path=opts)
    assert srv.require_confirmation is False


# ------------------------------------------------ confirmation (elicitation)

async def test_apply_asks_user_and_shows_diff(env):
    mcp, fake, _ = env
    plan = await call(mcp, "ha_plan_automation_upsert", config=NEW_AUTOMATION)
    await call(mcp, "ha_apply_change", change_id=plan["change_id"])
    assert len(fake.elicit_messages) == 1
    assert plan["change_id"] in fake.elicit_messages[0]
    assert "+alias: Hallway motion light" in fake.elicit_messages[0]


@pytest.mark.parametrize("answer", [("accept", False), ("decline", False), ("cancel", False)])
async def test_declined_confirmation_changes_nothing(env, answer):
    mcp, fake, store = env
    plan = await call(mcp, "ha_plan_service_call", domain="light", service="turn_on",
                      target={"entity_id": "light.porch"})
    fake.elicit = answer
    result = await call(mcp, "ha_apply_change", change_id=plan["change_id"])
    assert result["applied"] is False
    assert fake.service_calls == []
    assert store.list() == []  # plan discarded


async def test_client_without_dialogs_is_refused(env):
    mcp, fake, _ = env
    plan = await call(mcp, "ha_plan_service_call", domain="light", service="turn_on",
                      target={"entity_id": "light.porch"})
    fake.elicit = None
    with pytest.raises(ToolError, match="cannot show confirmation dialogs"):
        await call(mcp, "ha_apply_change", change_id=plan["change_id"])
    assert fake.service_calls == []

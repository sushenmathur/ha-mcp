"""MCP tools for planning and building Home Assistant automations and managing entities.

Read tools run freely. Every write is a two-step flow:
  1. an ``ha_plan_*`` tool computes and shows the diff, returning a ``change_id``;
  2. ``ha_apply_change(change_id)`` performs it, after the server asks the user to confirm
     through an MCP elicitation dialog. It refuses if the target changed since the plan.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from mcp.server.fastmcp import Context, FastMCP
from mcp.types import ClientCapabilities, ElicitationCapability
from pydantic import BaseModel, Field

from .automation import AutomationConfigError, normalise, slugify
from .changes import ChangeError, ChangeStore, to_yaml, unified_diff
from .client import HAClient, HAError, NotFound
from .config import ConfigError, ServerSettings, Settings

INSTRUCTIONS = """\
Home Assistant tools. Reading is safe. Changing anything is a two-step flow:
call an ha_plan_* tool, show the user the returned summary and diff in full, and ask them
to approve. Only call ha_apply_change after the user has explicitly approved that change_id
in this conversation. Never apply a change the user has not seen. Prefer one change per plan.
"""

# Services that deserve an explicit warning in the plan.
HIGH_IMPACT = {
    "homeassistant": "restarts, stops or reloads Home Assistant itself",
    "lock": "operates a physical lock",
    "alarm_control_panel": "arms or disarms the alarm",
    "cover": "moves doors, gates, garage doors or blinds",
    "hassio": "controls the supervisor, add-ons or backups",
    "recorder": "can purge recorded history",
    "climate": "changes heating or cooling",
    "water_heater": "changes the water heater",
    "valve": "opens or closes a valve",
    "siren": "sounds a siren",
}
ENTITY_FIELDS = ("name", "icon", "area_id", "disabled_by", "hidden_by", "entity_id")


def _entity_row(state: dict[str, Any] | None, reg: dict[str, Any] | None, areas: dict, devices: dict) -> dict:
    reg = reg or {}
    state = state or {}
    attrs = state.get("attributes", {})
    device = devices.get(reg.get("device_id") or "", {})
    area_id = reg.get("area_id") or device.get("area_id")
    return {
        "entity_id": state.get("entity_id") or reg.get("entity_id"),
        "name": reg.get("name") or attrs.get("friendly_name") or reg.get("original_name"),
        "state": state.get("state", "unavailable" if not state else None),
        "area": areas.get(area_id, {}).get("name") if area_id else None,
        "area_id": area_id,
        "device": (device.get("name_by_user") or device.get("name")) if device else None,
        "platform": reg.get("platform"),
        "disabled": bool(reg.get("disabled_by")),
        "hidden": bool(reg.get("hidden_by")),
    }


class Approval(BaseModel):
    approve: bool = Field(
        default=False,
        title="Apply this change",
        description="Tick to apply the change shown above to Home Assistant.",
    )


ELICIT_DIFF_LIMIT = 3500


def _client_can_elicit(ctx: Context | None) -> bool:
    try:
        session = ctx.session  # raises if there is no active request
    except (AttributeError, ValueError):
        return False
    return session.check_client_capability(ClientCapabilities(elicitation=ElicitationCapability()))


def create_server(
    settings: Settings | None = None,
    client: HAClient | None = None,
    store: ChangeStore | None = None,
    server_settings: ServerSettings | None = None,
) -> FastMCP:
    srv = server_settings or ServerSettings()
    mcp = FastMCP("home-assistant", instructions=INSTRUCTIONS, log_level=srv.log_level)
    changes = store or ChangeStore()
    state: dict[str, Any] = {"client": client, "settings": settings}

    def ha() -> HAClient:
        if state["client"] is None:
            if state["settings"] is None:
                state["settings"] = Settings.from_env()
            state["client"] = HAClient(state["settings"])
        return state["client"]

    async def registry_maps() -> tuple[dict, dict, dict]:
        entities, areas, devices = await ha().ws(
            {"type": "config/entity_registry/list"},
            {"type": "config/area_registry/list"},
            {"type": "config/device_registry/list"},
        )
        return (
            {e["entity_id"]: e for e in entities},
            {a["area_id"]: a for a in areas},
            {d["id"]: d for d in devices},
        )

    async def automation_config(automation_id: str) -> dict | None:
        try:
            return await ha().get(f"/api/config/automation/config/{automation_id}")
        except NotFound:
            return None

    async def resolve_automation_id(ref: str) -> str:
        """Accept an automation config id or an automation.* entity_id."""
        if not ref.startswith("automation."):
            return ref
        st = await ha().get(f"/api/states/{ref}")
        auto_id = (st or {}).get("attributes", {}).get("id")
        if not auto_id:
            raise HAError(
                f"{ref} has no config id, so it is defined in YAML outside the automation editor "
                "and cannot be edited through the API."
            )
        return str(auto_id)

    def plan_response(change, extra: dict | None = None) -> dict:
        return {
            **change.describe(),
            "diff": change.diff,
            **(extra or {}),
            "next_step": (
                "Show this summary and diff to the user and ask them to approve. If they approve, "
                f"call ha_apply_change with change_id '{change.change_id}'."
            ),
        }

    def guard(fn):
        """Turn configuration and Home Assistant errors into readable tool errors."""
        import functools

        @functools.wraps(fn)
        async def wrapper(*args, **kwargs):
            try:
                return await fn(*args, **kwargs)
            except (ConfigError, HAError, ChangeError, AutomationConfigError) as exc:
                raise RuntimeError(str(exc)) from None

        return wrapper

    # ------------------------------------------------------------------ read

    @mcp.tool()
    @guard
    async def ha_status() -> dict:
        """Check the connection to Home Assistant (through Cloudflare if configured) and
        return the version, location, time zone and unit system."""
        cfg = await ha().get("/api/config")
        return {
            "connected": True,
            "via_cloudflare_access": ha().settings.uses_cloudflare_access,
            "via_supervisor": ha().settings.via_supervisor,
            "confirmation": "server asks the user before every change"
            if srv.require_confirmation
            else "relies on the Claude Code permission prompt",
            "version": cfg.get("version"),
            "location_name": cfg.get("location_name"),
            "time_zone": cfg.get("time_zone"),
            "unit_system": cfg.get("unit_system"),
            "state": cfg.get("state"),
            "safe_mode": cfg.get("safe_mode"),
            "component_count": len(cfg.get("components", [])),
        }

    @mcp.tool()
    @guard
    async def ha_search_entities(
        query: str = "",
        domain: str = "",
        area: str = "",
        include_disabled: bool = False,
        limit: int = 50,
    ) -> dict:
        """Find entities. Filters (all optional, case-insensitive): text in the entity_id or
        name, a domain such as 'light' or 'binary_sensor', and an area name or area_id.
        Returns compact rows with state, area and device."""
        states = {s["entity_id"]: s for s in await ha().get("/api/states")}
        reg, areas, devices = await registry_maps()
        q, dom, ar = query.lower().strip(), domain.lower().strip(), area.lower().strip()
        rows = []
        for entity_id in sorted(set(states) | set(reg)):
            row = _entity_row(states.get(entity_id), reg.get(entity_id), areas, devices)
            if row["disabled"] and not include_disabled:
                continue
            if dom and not entity_id.startswith(dom + "."):
                continue
            if q and q not in entity_id.lower() and q not in str(row["name"] or "").lower():
                continue
            if ar and ar not in {str(row["area"] or "").lower(), str(row["area_id"] or "").lower()}:
                continue
            rows.append(row)
        limit = max(1, min(limit, 500))
        return {"total_matches": len(rows), "returned": min(len(rows), limit), "entities": rows[:limit]}

    @mcp.tool()
    @guard
    async def ha_get_entity(entity_id: str) -> dict:
        """Full detail for one entity: current state, attributes and registry entry."""
        try:
            st = await ha().get(f"/api/states/{entity_id}")
        except NotFound:
            st = None
        reg, areas, devices = await registry_maps()
        if st is None and entity_id not in reg:
            raise RuntimeError(f"Entity {entity_id} does not exist.")
        return {
            "summary": _entity_row(st, reg.get(entity_id), areas, devices),
            "attributes": (st or {}).get("attributes", {}),
            "last_changed": (st or {}).get("last_changed"),
            "registry": reg.get(entity_id),
        }

    @mcp.tool()
    @guard
    async def ha_list_areas() -> list[dict]:
        """List areas (area_id, name, floor) so automations and entities can be placed correctly."""
        (areas,) = await ha().ws({"type": "config/area_registry/list"})
        return [
            {"area_id": a["area_id"], "name": a["name"], "floor_id": a.get("floor_id")} for a in areas
        ]

    @mcp.tool()
    @guard
    async def ha_list_services(domain: str = "") -> Any:
        """Without a domain: every domain and its service names. With a domain: each service's
        description and fields, to build correct action data."""
        services = await ha().get("/api/services")
        if not domain:
            return {d["domain"]: sorted(d["services"]) for d in services}
        for d in services:
            if d["domain"] == domain:
                return d["services"]
        raise RuntimeError(f"No services for domain '{domain}'.")

    @mcp.tool()
    @guard
    async def ha_list_automations() -> list[dict]:
        """List automations with their config id (needed to edit them), alias, on/off state and
        when they last ran. Automations without an id are YAML-only and read-only here."""
        states = await ha().get("/api/states")
        return [
            {
                "entity_id": s["entity_id"],
                "automation_id": s["attributes"].get("id"),
                "alias": s["attributes"].get("friendly_name"),
                "state": s["state"],
                "last_triggered": s["attributes"].get("last_triggered"),
                "mode": s["attributes"].get("mode"),
            }
            for s in states
            if s["entity_id"].startswith("automation.")
        ]

    @mcp.tool()
    @guard
    async def ha_get_automation(automation: str) -> dict:
        """Get one automation's config as YAML. Accepts its config id or its automation.* entity_id."""
        automation_id = await resolve_automation_id(automation)
        cfg = await automation_config(automation_id)
        if cfg is None:
            raise RuntimeError(f"No automation with id '{automation_id}'.")
        return {"automation_id": automation_id, "yaml": to_yaml(cfg)}

    @mcp.tool()
    @guard
    async def ha_get_history(entity_id: str, hours: float = 24, max_points: int = 200) -> dict:
        """State history for an entity over the last N hours (max 168), to understand
        behaviour before designing an automation."""
        hours = max(0.1, min(hours, 168))
        start = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=hours)).isoformat()
        data = await ha().get(
            f"/api/history/period/{start}",
            params={"filter_entity_id": entity_id, "minimal_response": "", "no_attributes": ""},
        )
        points = [
            {"state": p.get("state"), "at": p.get("last_changed")} for p in (data[0] if data else [])
        ]
        return {
            "entity_id": entity_id,
            "hours": hours,
            "changes": len(points),
            "points": points[-max(1, min(max_points, 1000)) :],
        }

    @mcp.tool()
    @guard
    async def ha_render_template(template: str) -> str:
        """Render a Jinja template in Home Assistant (read-only). Use it to test template
        conditions and values before putting them in an automation."""
        return await ha().post("/api/template", {"template": template})

    @mcp.tool()
    @guard
    async def ha_check_config() -> dict:
        """Run Home Assistant's configuration check (does not change or reload anything)."""
        return await ha().post("/api/config/core/check_config")

    # ------------------------------------------------------------------ plan

    @mcp.tool()
    @guard
    async def ha_plan_automation_upsert(config: dict | str, automation_id: str = "") -> dict:
        """Plan creating or updating an automation. Pass the full automation as a mapping or
        YAML string (alias, description, triggers, conditions, actions, mode). For an update,
        pass the existing automation_id; for a new one, leave it blank and one is derived from
        the alias. Returns a change_id and a diff. Nothing is changed until ha_apply_change."""
        if not automation_id:
            from .automation import parse_config

            raw = parse_config(config)
            automation_id = str(raw.get("id") or slugify(str(raw.get("alias", ""))))
        automation_id = await resolve_automation_id(automation_id)
        new_cfg, warnings = normalise(config, automation_id)
        current = await automation_config(automation_id)
        if current == new_cfg:
            return {"no_change": True, "automation_id": automation_id, "message": "Already identical."}

        async def snapshot():
            return await automation_config(automation_id)

        async def execute():
            await ha().post(f"/api/config/automation/config/{automation_id}", new_cfg)
            return {"automation_id": automation_id, "saved": True}

        verb = "Update" if current is not None else "Create"
        change = changes.add(
            kind="automation_upsert",
            target=f"automation id '{automation_id}'",
            summary=f"{verb} automation '{new_cfg['alias']}' (id {automation_id}). Home Assistant "
            "validates and reloads automations on save.",
            diff=unified_diff(current, new_cfg, f"automations/{automation_id}"),
            base=current,
            snapshot=snapshot,
            execute=execute,
            warnings=warnings,
        )
        return plan_response(change, {"automation_id": automation_id, "yaml": to_yaml(new_cfg)})

    @mcp.tool()
    @guard
    async def ha_plan_automation_delete(automation: str) -> dict:
        """Plan deleting an automation (config id or automation.* entity_id). Returns a change_id
        and shows the config that would be removed."""
        automation_id = await resolve_automation_id(automation)
        current = await automation_config(automation_id)
        if current is None:
            raise RuntimeError(f"No automation with id '{automation_id}'.")

        async def snapshot():
            return await automation_config(automation_id)

        async def execute():
            await ha().delete(f"/api/config/automation/config/{automation_id}")
            return {"automation_id": automation_id, "deleted": True}

        change = changes.add(
            kind="automation_delete",
            target=f"automation id '{automation_id}'",
            summary=f"Delete automation '{current.get('alias', automation_id)}' (id {automation_id}). "
            "This cannot be undone except by recreating it from the YAML shown.",
            diff=unified_diff(current, None, f"automations/{automation_id}"),
            base=current,
            snapshot=snapshot,
            execute=execute,
            warnings=["Deletion is permanent."],
        )
        return plan_response(change)

    @mcp.tool()
    @guard
    async def ha_plan_entity_update(
        entity_id: str,
        name: str | None = None,
        icon: str | None = None,
        area_id: str | None = None,
        new_entity_id: str | None = None,
        disabled: bool | None = None,
        hidden: bool | None = None,
    ) -> dict:
        """Plan changes to an entity's registry entry: display name, icon, area, entity_id
        rename, enable/disable or hide/show. Pass only the fields to change; use an empty string
        for name, icon or area_id to clear it. Returns a change_id and a diff."""
        (current,) = await ha().ws({"type": "config/entity_registry/get", "entity_id": entity_id})

        def view(entry: dict) -> dict:
            return {k: entry.get(k) for k in ENTITY_FIELDS}

        before = view(current)
        updates: dict[str, Any] = {}
        if name is not None:
            updates["name"] = name or None
        if icon is not None:
            updates["icon"] = icon or None
        if area_id is not None:
            if area_id:
                (areas,) = await ha().ws({"type": "config/area_registry/list"})
                if area_id not in {a["area_id"] for a in areas}:
                    raise RuntimeError(f"Unknown area_id '{area_id}'. Use ha_list_areas.")
            updates["area_id"] = area_id or None
        if new_entity_id and new_entity_id != entity_id:
            if new_entity_id.split(".")[0] != entity_id.split(".")[0]:
                raise RuntimeError("new_entity_id must keep the same domain.")
            updates["new_entity_id"] = new_entity_id
        if disabled is not None:
            updates["disabled_by"] = "user" if disabled else None
        if hidden is not None:
            updates["hidden_by"] = "user" if hidden else None

        after = dict(before)
        for key, value in updates.items():
            after["entity_id" if key == "new_entity_id" else key] = value
        if after == before:
            return {"no_change": True, "entity_id": entity_id, "message": "Nothing to change."}

        warnings = []
        if "new_entity_id" in updates:
            warnings.append(
                "Renaming the entity_id breaks automations, scripts, dashboards and templates that "
                "use the old id. Search for it with ha_list_automations/ha_get_automation first."
            )
        if updates.get("disabled_by") == "user":
            warnings.append("A disabled entity stops updating and drops out of automations.")

        async def snapshot():
            (entry,) = await ha().ws({"type": "config/entity_registry/get", "entity_id": entity_id})
            return view(entry)

        async def execute():
            (result,) = await ha().ws(
                {"type": "config/entity_registry/update", "entity_id": entity_id, **updates}
            )
            entry = result.get("entity_entry", result) if isinstance(result, dict) else result
            return {"entity": view(entry) if isinstance(entry, dict) else entry}

        change = changes.add(
            kind="entity_update",
            target=f"entity {entity_id}",
            summary=f"Update registry entry for {entity_id}: " + ", ".join(sorted(updates)),
            diff=unified_diff(before, after, f"entity_registry/{entity_id}"),
            base=before,
            snapshot=snapshot,
            execute=execute,
            warnings=warnings,
        )
        return plan_response(change)

    @mcp.tool()
    @guard
    async def ha_plan_service_call(
        domain: str,
        service: str,
        target: dict | None = None,
        data: dict | None = None,
    ) -> dict:
        """Plan calling a service, e.g. light.turn_on, automation.trigger or automation.turn_off.
        target takes entity_id / area_id / device_id (string or list); data holds service fields.
        Returns a change_id; the service is only called by ha_apply_change."""
        services = await ha().get("/api/services")
        known = {d["domain"]: d["services"] for d in services}
        if domain not in known or service not in known[domain]:
            raise RuntimeError(f"Service {domain}.{service} does not exist. Use ha_list_services.")
        payload = {**(data or {}), **(target or {})}
        warnings = []
        if domain in HIGH_IMPACT:
            warnings.append(f"{domain}.{service} {HIGH_IMPACT[domain]}.")
        if not target:
            warnings.append("No target given: the service may apply to every matching entity.")

        async def snapshot():
            return None  # a service call has no prior state to compare

        async def execute():
            result = await ha().post(f"/api/services/{domain}/{service}", payload)
            changed = [s.get("entity_id") for s in result or [] if isinstance(s, dict)]
            return {"called": f"{domain}.{service}", "changed_entities": changed}

        change = changes.add(
            kind="service_call",
            target=f"{domain}.{service}",
            summary=f"Call {domain}.{service}",
            diff=to_yaml({"service": f"{domain}.{service}", "target": target or {}, "data": data or {}}),
            base=None,
            snapshot=snapshot,
            execute=execute,
            warnings=warnings,
        )
        return plan_response(change)

    # ----------------------------------------------------------------- apply

    @mcp.tool()
    @guard
    async def ha_apply_change(change_id: str, ctx: Context) -> dict:
        """Apply ONE previously planned change. Call this only after the user has seen the plan's
        diff and explicitly approved this change_id. The server then asks the user directly to
        confirm (a dialog in Claude Code); if they decline, nothing is changed and the plan is
        discarded. Refuses if the target changed since the plan."""
        change = changes.get(change_id)
        if srv.require_confirmation:
            if not _client_can_elicit(ctx):
                raise ChangeError(
                    "This client cannot show confirmation dialogs (MCP elicitation), and the server "
                    "requires one before any change. Use Claude Code, or set require_confirmation "
                    "to false in the add-on options."
                )
            diff = change.diff
            if len(diff) > ELICIT_DIFF_LIMIT:
                diff = diff[:ELICIT_DIFF_LIMIT] + "\n... (diff truncated; full diff was shown in the plan)"
            warnings = "".join(f"\n! {w}" for w in change.warnings)
            answer = await ctx.elicit(
                message=f"Home Assistant change {change.change_id}\n{change.summary}{warnings}\n\n{diff}",
                schema=Approval,
            )
            if answer.action != "accept" or not answer.data.approve:
                changes.cancel(change_id)
                return {
                    "applied": False,
                    "change_id": change_id,
                    "reason": "The user did not approve the change in the confirmation dialog. "
                    "Nothing was changed and the plan was discarded.",
                }
        change, result = await changes.apply(change_id)
        return {"applied": True, "change_id": change.change_id, "summary": change.summary, "result": result}

    @mcp.tool()
    @guard
    async def ha_list_pending_changes() -> list[dict]:
        """List planned changes that have not been applied, cancelled or expired."""
        return [c.describe() for c in changes.list()]

    @mcp.tool()
    @guard
    async def ha_cancel_change(change_id: str) -> dict:
        """Discard a planned change without applying it."""
        return {"cancelled": changes.cancel(change_id), "change_id": change_id}

    return mcp

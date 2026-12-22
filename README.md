# Home Assistant plugin for Claude Code

Plan and build Home Assistant automations and manage entities from Claude Code. Claude connects to your Home Assistant through a Cloudflare Tunnel (optionally protected by Cloudflare Access) using a bundled MCP server.

**Writes are always confirmed.** Claude can read freely, but every change (automation create/update/delete, entity changes, service calls) is first *planned* as a diff. It is only applied after you approve it, and Claude Code shows a permission prompt every time.

```
ha-claude-plugin/                     ← marketplace (add this folder or its GitHub repo)
├── .claude-plugin/marketplace.json
└── plugins/home-assistant/           ← the plugin
    ├── .claude-plugin/plugin.json    ← manifest + settings (URL, token, Cloudflare)
    ├── .mcp.json                     ← starts the MCP server with uv
    ├── hooks/hooks.json              ← forces a prompt before any change is applied
    ├── scripts/confirm-ha-write.sh
    ├── skills/                       ← /home-assistant:plan-automation, build-automation,
    │                                    manage-entities, ha-status
    └── server/                       ← Python MCP server + tests
```

## What you can do

| Slash command | What it does |
| --- | --- |
| `/home-assistant:plan-automation <idea>` | Finds the right entities, checks history and existing automations, and writes a plan. Read-only. |
| `/home-assistant:build-automation <request>` | Writes the YAML, shows the diff, saves after you approve, then verifies it. |
| `/home-assistant:manage-entities <request>` | Searches and audits entities; renames, sets areas or icons, enables/disables, hides, or controls them, each change approved. |
| `/home-assistant:ha-status` | Checks the connection and troubleshoots Cloudflare or token problems. |

You can also just ask, e.g. *"Turn the hallway light on when there's motion after sunset and off after two minutes."* Claude picks the right skill.

### MCP tools

| Read (no approval) | Plan a change (no change made) | Apply |
| --- | --- | --- |
| `ha_status`, `ha_search_entities`, `ha_get_entity`, `ha_list_areas`, `ha_list_services`, `ha_list_automations`, `ha_get_automation`, `ha_get_history`, `ha_render_template`, `ha_check_config`, `ha_list_pending_changes` | `ha_plan_automation_upsert`, `ha_plan_automation_delete`, `ha_plan_entity_update`, `ha_plan_service_call`, `ha_cancel_change` | `ha_apply_change` |

### How safe writes work

1. A `ha_plan_*` tool reads the live config, builds the new version, and returns a **change_id**, a **diff** and any **warnings** (for example, an entity_id rename that will break automations, or unlocking a lock). Nothing is changed.
2. Claude shows you the diff and asks for approval.
3. `ha_apply_change(change_id)` makes the change. The plugin's `PreToolUse` hook returns `ask`, so Claude Code always shows a permission prompt for it, even if you have allow-listed the tool.
4. Before applying, the server re-reads the target. If it changed since the plan (for example, you edited it in the UI), nothing is applied and Claude re-plans.
5. Changes are single-use and expire after 15 minutes.

## Requirements

- Claude Code **2.1.285 or later** (plugin settings and `claude plugin configure`). Check with `claude --version`.
- [uv](https://docs.astral.sh/uv/getting-started/installation/) on your PATH. It installs Python 3.11+ and the server's dependencies automatically on first start.
  - macOS/Linux: `curl -LsSf https://astral.sh/uv/install.sh | sh`
  - Windows: `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`
- Home Assistant 2024.10 or later is recommended (the plugin writes the current `triggers`/`actions` syntax).
- Automations created in the UI editor (stored in `automations.yaml`). Automations written by hand in other YAML files have no `id` and are read-only here.

> Claude Code runs this server locally over stdio. It does not work on claude.ai or Cowork, which need a remote connector.

## 1. Set up Home Assistant and Cloudflare

You may have some of this already.

1. **Cloudflare Tunnel.** Run `cloudflared` (the Home Assistant *Cloudflared* add-on or a container) and add a public hostname such as `ha.example.com` → `http://homeassistant:8123` (or `http://localhost:8123`).
2. **Trust the proxy in Home Assistant.** In `configuration.yaml`:
   ```yaml
   http:
     use_x_forwarded_for: true
     trusted_proxies:
       - 172.30.33.0/24   # Cloudflared add-on network; use your cloudflared host/container IP otherwise
   ```
   Restart Home Assistant.
3. **WebSockets.** In the Cloudflare dashboard, open the zone, then **Network**, and make sure **WebSockets** is on. The entity and area tools use the WebSocket API.
4. **Cloudflare Access (recommended).** In Zero Trust:
   - **Access → Service Auth → Service Tokens → Create**. Copy the **Client ID** and **Client Secret**; the secret is shown once.
   - On the Access application for `ha.example.com`, add a policy with action **Service Auth** that includes this service token. Keep your normal login policy for browsers.
   - If you use the Home Assistant mobile app on the same hostname, check it still works with your Access setup.
5. **Long-lived token.** In Home Assistant, open your profile, then **Security → Long-lived access tokens → Create token**. Consider a dedicated Home Assistant user for Claude. It must be an **administrator** to edit automations and the entity registry.

Quick check from a terminal (replace the values; this does not store anything):

```bash
curl -s -H "Authorization: Bearer $HA_TOKEN" -H "CF-Access-Client-Id: $CF_ID" -H "CF-Access-Client-Secret: $CF_SECRET" https://ha.example.com/api/
```

You should see `{"message":"API running."}`.

## 2. Install the plugin

From a local copy of this repository:

```bash
claude plugin marketplace add /absolute/path/to/ha-claude-plugin
```

```bash
claude plugin install home-assistant@ha-local
```

Or inside Claude Code: `/plugin marketplace add /absolute/path/to/ha-claude-plugin`, then `/plugin install home-assistant@ha-local`. If you push this repo to GitHub, use `owner/repo` instead of the path.

## 3. Configure it

Inside Claude Code run:

```
/plugin configure home-assistant@ha-local
```

| Setting | Value | Stored |
| --- | --- | --- |
| Home Assistant URL | `https://ha.example.com` (no trailing slash) | settings.json |
| Long-lived access token | from step 1.5 | Claude Code credential store (sensitive) |
| Cloudflare Access client ID | from step 1.4, or blank | settings.json |
| Cloudflare Access client secret | from step 1.4, or blank | Claude Code credential store (sensitive) |

Restart Claude Code, then run `/home-assistant:ha-status`.

Never paste the token or secret into a chat or commit them to a repository. The plugin only reads them from these settings.

### Optional environment variables

| Variable | Default | Use |
| --- | --- | --- |
| `HA_VERIFY_SSL` | `true` | Set `false` only for a LAN URL with a self-signed certificate. |
| `HA_TIMEOUT` | `20` | Request timeout in seconds. |

## Example session

> **You:** /home-assistant:build-automation Turn on the porch light at sunset, but only if someone's home.
>
> **Claude:** *(finds `light.porch` and `zone.home`, then plans the change)* Here's the change, `chg_3f9a1c2e`:
> ```diff
> +id: porch_light_at_sunset
> +alias: Porch light at sunset when home
> +triggers:
> +- trigger: sun
> +  event: sunset
> +conditions:
> +- condition: numeric_state
> +  entity_id: zone.home
> +  above: 0
> ...
> ```
> Apply this change to Home Assistant?
>
> **You:** Yes. *(Claude Code shows a permission prompt and you approve it.)*
>
> **Claude:** Saved and verified. `automation.porch_light_at_sunset_when_home` is on.

## Troubleshooting

Run `/home-assistant:ha-status`. It maps each error to a fix. The common ones:

- **"Cloudflare Access redirected to its login page"**: the service token is missing or wrong, or the Access application has no *Service Auth* policy for it.
- **HTTP 400 on every request**: `trusted_proxies` is missing in Home Assistant.
- **WebSocket refused**: WebSockets are off in Cloudflare, or Access blocks the upgrade.
- **Server doesn't start**: `uv` isn't installed or isn't on PATH. Run `/mcp` to see the server's status (`plugin:home-assistant:ha`).
- **"YAML-only automation"**: it has no `id` because it isn't in `automations.yaml`. Move it into the UI editor to manage it here.

## Development

Run the tests (no Home Assistant needed; they use a fake REST and WebSocket server):

```bash
cd plugins/home-assistant/server
```

```bash
uv run --with "mcp>=1.12,<2" --with "httpx>=0.27,<1" --with "websockets>=14,<17" --with "pyyaml>=6,<7" --with pytest --with pytest-asyncio python -m pytest -q
```

Validate the plugin and marketplace:

```bash
claude plugin validate ./plugins/home-assistant
```

```bash
claude plugin validate .
```

## Limits

- Scripts, scenes, helpers, dashboards and integrations are read-only through `ha_search_entities` and services; there are no dedicated editing tools for them yet.
- Each change is applied on its own. Batches are a series of approved changes, not a transaction.
- Pending changes live in memory and are lost when Claude Code restarts. Plan them again.

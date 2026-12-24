# Home Assistant MCP for Claude Code

Plan and build Home Assistant automations and manage entities from Claude Code.

The MCP server runs **inside Home Assistant as an add-on** and is published through your **Cloudflare Tunnel**, protected by **Cloudflare Access** and an **API key**. Claude Code connects to it over HTTPS, so nothing needs to run on your computer apart from Claude Code itself.

**Writes are always confirmed.** Claude can read freely, but every change is first planned as a diff. When Claude applies it, the add-on shows you a confirmation dialog in Claude Code, and only your approval makes the change.

```
Claude Code (laptop) ──HTTPS──▶ Cloudflare Access ──Tunnel──▶ MCP add-on ──Supervisor──▶ Home Assistant
   plugin: skills,                service token               API key check,
   MCP URL + keys                                             plan / confirm / apply
```

## Repository layout

```
ha-mcp/
├── repository.yaml                  ← Home Assistant add-on repository
├── ha_mcp_server/                   ← the add-on (MCP server)
│   ├── config.yaml, build.yaml, Dockerfile, DOCS.md
│   ├── app/                         ← Python server (ha_mcp package)
│   └── tests/                       ← 43 tests: fake Home Assistant, HTTP end-to-end
├── .claude-plugin/marketplace.json  ← Claude Code marketplace "ha-local"
└── plugins/home-assistant/          ← Claude Code plugin
    ├── .claude-plugin/plugin.json   ← settings: MCP URL, API key, Cloudflare token
    ├── .mcp.json                    ← remote HTTP MCP connection
    ├── hooks/                       ← extra permission prompt before changes
    └── skills/                      ← plan-automation, build-automation,
                                       manage-entities, ha-status
```

## What you can do

| Slash command | What it does |
| --- | --- |
| `/home-assistant:plan-automation <idea>` | Finds the right entities, checks history and existing automations, and writes a plan. Read-only. |
| `/home-assistant:build-automation <request>` | Writes the YAML, shows the diff, saves after you approve, then verifies it. |
| `/home-assistant:manage-entities <request>` | Searches and audits entities; renames, sets areas or icons, enables/disables, hides, or controls them, each change approved. |
| `/home-assistant:ha-status` | Checks the connection and troubleshoots it. |

### MCP tools

| Read (no approval) | Plan a change (no change made) | Apply |
| --- | --- | --- |
| `ha_status`, `ha_search_entities`, `ha_get_entity`, `ha_list_areas`, `ha_list_services`, `ha_list_automations`, `ha_get_automation`, `ha_get_history`, `ha_render_template`, `ha_check_config`, `ha_list_pending_changes` | `ha_plan_automation_upsert`, `ha_plan_automation_delete`, `ha_plan_entity_update`, `ha_plan_service_call`, `ha_cancel_change` | `ha_apply_change` |

### How changes are approved

1. A `ha_plan_*` tool reads the live config and returns a **change_id**, a **diff** and **warnings** (for example, an entity_id rename that breaks automations, or unlocking a lock). Nothing is changed.
2. Claude shows you the plan and asks whether to apply it.
3. `ha_apply_change` makes the add-on open a **confirmation dialog** in Claude Code showing the change and diff. Claude cannot answer it for you. Declining discards the plan.
4. The plugin's hook also asks Claude Code to show its normal permission prompt for `ha_apply_change`.
5. If the target changed since the plan (for example, you edited it in the UI), nothing is applied.
6. Plans are single-use and expire after 15 minutes.

## Setup

You'll need:

- Home Assistant OS or Supervised (for add-ons). For a Docker-only install, see [Running without add-ons](#running-without-add-ons).
- A Cloudflare Tunnel already serving your Home Assistant (for example `https://ha.example.com`).
- Claude Code 2.1.285 or later on your computer, with Git installed.

### 1. Install the add-on

1. In Home Assistant, go to **Settings → Add-ons → Add-on Store**.
2. Open the **⋮** menu (top right), choose **Repositories**, add `https://github.com/sushenmathur/ha-mcp` and click **Add**, then **Close**.
3. Refresh the page. **MCP Server for Claude Code** appears in its own section near the bottom. Open it and click **Install**. The image builds on your Home Assistant, which takes a few minutes.
4. On the add-on's **Info** tab, note its **Hostname** (for this repository it should be `d05a33d7-ha-mcp-server`). The tunnel points at it in step 3.

Updates show up in the Add-on Store like any other add-on.

<details><summary>Alternative: install as a local add-on (for a private fork)</summary>

Copy the `ha_mcp_server` folder into the `addons` share (Samba share or Terminal & SSH add-on), then **Add-on Store → ⋮ → Check for updates** and install it from **Local add-ons**. Its hostname is then `local-ha-mcp-server`.
</details>

### 2. Configure the add-on

1. Generate an API key in PowerShell:
   ```powershell
   $b = New-Object byte[] 36; [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b); [Convert]::ToBase64String($b)
   ```
   Keep it somewhere safe, such as a password manager. You'll need it again in step 5.
2. On the add-on's **Configuration** tab, paste the key into `mcp_api_key`. Leave `require_confirmation` on, and `ha_url` and `ha_token` blank. Save.
3. **Start** the add-on and open **Log**. You should see `listening on 0.0.0.0:8099/mcp (Home Assistant via Supervisor proxy; confirmation on)`.

### 3. Publish it through Cloudflare

Use a **separate hostname** for the MCP server, for example `ha-mcp.example.com`.

**Tunnel route**

- **Cloudflared add-on, configured in the add-on:** add to its configuration:
  ```yaml
  additional_hosts:
    - hostname: ha-mcp.example.com
      service: http://d05a33d7-ha-mcp-server:8099   # the add-on's Hostname from step 1
  ```
  Restart the Cloudflared add-on.
- **Tunnel managed in the Cloudflare dashboard:** go to **Zero Trust → Networks → Tunnels**, open your tunnel, then **Public hostnames → Add**. Use subdomain `ha-mcp`, your domain, type `HTTP`, URL `d05a33d7-ha-mcp-server:8099` (the add-on's Hostname from step 1). If cloudflared does *not* run as a Home Assistant add-on, open port 8099 in the add-on's **Network** settings and use `<home-assistant-ip>:8099` instead.

**Cloudflare Access** (required: this endpoint can control your home)

1. **Zero Trust → Access → Service Auth → Service Tokens → Create service token.** Copy the **Client ID** and **Client Secret**; the secret is only shown once.
2. **Zero Trust → Access → Applications → Add an application → Self-hosted.** Set the domain to `ha-mcp.example.com`.
3. Add a policy with action **Service Auth** and include the service token from step 1. Don't add a browser login policy; only Claude Code needs to reach this hostname.
4. In the zone's **Network** settings, check that **WebSockets** is on. Streaming responses need it.

**Test from your computer** (PowerShell; use `curl.exe`, not `curl`):

```powershell
curl.exe -s https://ha-mcp.example.com/health -H "CF-Access-Client-Id: <id>" -H "CF-Access-Client-Secret: <secret>"
```

You should get `{"status": "ok"}`. HTML means Cloudflare blocked the request; recheck the Access policy.

### 4. Install the Claude Code plugin

On your computer:

```powershell
claude plugin marketplace add sushenmathur/ha-mcp
```

```powershell
claude plugin install home-assistant@ha-local
```

If you installed version 0.1 earlier, run `claude plugin marketplace update ha-local` and `claude plugin update home-assistant@ha-local` instead.

### 5. Configure the plugin

Start `claude` and run `/plugin configure home-assistant@ha-local`:

| Setting | Value |
| --- | --- |
| MCP server URL | `https://ha-mcp.example.com/mcp` (ending in `/mcp`) |
| MCP API key | the key from step 2 |
| Cloudflare Access client ID | from step 3 |
| Cloudflare Access client secret | from step 3 |

The API key and the Cloudflare secret are stored in Claude Code's credential store. Never paste them into a chat.

Restart Claude Code. Run `/mcp` and check that `plugin:home-assistant:ha` is **connected**, then run `/home-assistant:ha-status`.

### 6. Test approval safely

Ask Claude: *"Plan renaming one unimportant entity, show me the diff, then apply it."* You should see the add-on's confirmation dialog. Decline once to check that nothing changes, then try again and approve.

### 7. Fewer permission prompts (optional)

By default Claude Code asks before every MCP tool call, including reads. Reads and plans never change Home Assistant, so you can allow them. Keep `ha_apply_change` off the list: it is the only tool that writes, and it should keep its permission prompt as well as the add-on's Approve dialog.

Add these rules to `permissions.allow` in `~/.claude/settings.json` (Windows: `%USERPROFILE%\.claude\settings.json`):

```json
{
  "permissions": {
    "allow": [
      "mcp__plugin_home-assistant_ha__ha_status",
      "mcp__plugin_home-assistant_ha__ha_search_entities",
      "mcp__plugin_home-assistant_ha__ha_get_entity",
      "mcp__plugin_home-assistant_ha__ha_list_areas",
      "mcp__plugin_home-assistant_ha__ha_list_services",
      "mcp__plugin_home-assistant_ha__ha_list_automations",
      "mcp__plugin_home-assistant_ha__ha_get_automation",
      "mcp__plugin_home-assistant_ha__ha_get_history",
      "mcp__plugin_home-assistant_ha__ha_render_template",
      "mcp__plugin_home-assistant_ha__ha_check_config",
      "mcp__plugin_home-assistant_ha__ha_plan_automation_upsert",
      "mcp__plugin_home-assistant_ha__ha_plan_automation_delete",
      "mcp__plugin_home-assistant_ha__ha_plan_entity_update",
      "mcp__plugin_home-assistant_ha__ha_plan_service_call",
      "mcp__plugin_home-assistant_ha__ha_list_pending_changes",
      "mcp__plugin_home-assistant_ha__ha_cancel_change"
    ]
  }
}
```

If the file already has settings, merge the rules into its existing `permissions.allow` list. On macOS or Linux this command does the merge for you and backs up the file first:

```bash
cp ~/.claude/settings.json ~/.claude/settings.json.bak 2>/dev/null; python3 - <<'EOF'
import json, pathlib
p = pathlib.Path.home() / ".claude" / "settings.json"
s = json.loads(p.read_text()) if p.exists() else {}
tools = ["ha_status", "ha_search_entities", "ha_get_entity", "ha_list_areas",
         "ha_list_services", "ha_list_automations", "ha_get_automation",
         "ha_get_history", "ha_render_template", "ha_check_config",
         "ha_plan_automation_upsert", "ha_plan_automation_delete",
         "ha_plan_entity_update", "ha_plan_service_call",
         "ha_list_pending_changes", "ha_cancel_change"]
allow = s.setdefault("permissions", {}).setdefault("allow", [])
for t in tools:
    rule = f"mcp__plugin_home-assistant_ha__{t}"
    if rule not in allow:
        allow.append(rule)
p.parent.mkdir(exist_ok=True)
p.write_text(json.dumps(s, indent=2) + "\n")
print("Done. Allow rules now:", len(allow))
EOF
```

Restart Claude Code afterwards. You can also pick **Yes, and don't ask again** at each prompt, which allows one tool at a time.

## Running without add-ons

For Home Assistant Container or Core, run the server as a container beside Home Assistant:

```yaml
# docker-compose.yml
services:
  ha-mcp:
    build: ./ha_mcp_server
    restart: unless-stopped
    ports:
      - "8099:8099"
    environment:
      MCP_API_KEY: ${MCP_API_KEY}          # from a .env file, never committed
      HA_URL: http://homeassistant:8123    # or http://<ip>:8123
      HA_TOKEN: ${HA_TOKEN}                # long-lived token of an admin user
```

Then follow steps 3 to 6, pointing the tunnel at this container.

## Troubleshooting

Run `/home-assistant:ha-status`. It maps each error to a fix. The common ones:

- **401 in `/mcp`**: the plugin's API key doesn't match the add-on's.
- **302/403 or HTML**: Cloudflare Access is blocking the request; check the service token and the Service Auth policy.
- **502/530**: the tunnel can't reach the add-on; check the tunnel uses the add-on's Hostname from its Info tab, port 8099, and that the add-on is running.
- **404**: the MCP URL must end in `/mcp`.
- **Apply timed out**: answer the confirmation dialog within about 90 seconds.

## Development

```bash
cd ha_mcp_server
```

```bash
uv run --with-requirements requirements.txt --with pytest --with pytest-asyncio python -m pytest -q
```

Run locally over stdio for debugging (`MCP_TRANSPORT=stdio`, with `HA_URL` and `HA_TOKEN` set) with `uv run --script app/server.py`.

```bash
claude plugin validate ./plugins/home-assistant
```

## Limits

- Scripts, scenes, helpers and dashboards are readable and controllable through services, but there are no dedicated editing tools for them yet.
- Each change is applied on its own. Batches are a series of approved changes, not a transaction.
- Pending plans live in the add-on's memory and are lost when it restarts. Plan them again.
- Only clients that support MCP elicitation (Claude Code) can approve changes. Others can read but not change anything.

---
name: ha-status
description: Check the plugin's connection to the Home Assistant MCP add-on through Cloudflare and troubleshoot setup problems (MCP URL, API key, Cloudflare Access, tunnel, add-on). Use when Home Assistant tools fail or are missing, after first install, or when the user asks whether Home Assistant is connected.
---

# Home Assistant connection check

The plugin connects Claude Code to a remote MCP server running as a Home Assistant add-on, published through a Cloudflare Tunnel at its own hostname (for example `https://ha-mcp.example.com/mcp`).

1. If the `ha_*` tools are not available at all, the MCP connection failed. Ask the user to run `/mcp` and look at `plugin:home-assistant:ha`; its status and error point to the cause in the table below.
2. Call `ha_status`. If it works, report the Home Assistant version, location, time zone and the `confirmation` mode, then call `ha_list_areas` to confirm the WebSocket API works too.
3. Match any error:

| Symptom | Likely cause | Fix |
| --- | --- | --- |
| `/mcp` shows 401 / "invalid or missing API key" | Plugin API key differs from the add-on's `mcp_api_key` | `/plugin configure home-assistant@ha-local`, re-enter the key, restart Claude Code |
| `/mcp` shows 302/403, or an HTML login page | Cloudflare Access blocked it | Check the service token ID/secret and that the Access application for the MCP hostname has a **Service Auth** policy including that token |
| `/mcp` shows 502/530 or connection failure | Tunnel route or add-on down | Check the add-on is running (its log says "listening on 0.0.0.0:8099/mcp") and the tunnel's public hostname points to the add-on's Hostname (shown on its Info tab, e.g. `d05a33d7-ha-mcp-server`) on port 8099 |
| 404 | URL missing `/mcp` | Set the MCP URL to end in `/mcp` |
| `ha_status` says it cannot reach Home Assistant | Add-on can't talk to Core | Restart the add-on; check the add-on log |
| "cannot show confirmation dialogs" on apply | Client without MCP elicitation | Use Claude Code (terminal); other clients can't approve changes |
| Apply timed out | The confirmation dialog was left open over ~90 seconds | Run `ha_list_pending_changes`; plan again if needed and approve promptly |

Never ask the user to paste the API key, token or Cloudflare secret into the chat. They are set only through `/plugin configure` and the add-on's Configuration tab.

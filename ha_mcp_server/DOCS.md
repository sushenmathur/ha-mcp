# MCP Server for Claude Code

This add-on runs an MCP (Model Context Protocol) server inside Home Assistant. Claude Code connects to it over HTTPS, through your Cloudflare Tunnel, to plan and build automations and manage entities. Nothing runs on the computer where Claude Code is installed.

## Safety model

- Claude can **read** freely: entities, areas, services, automations, history, templates.
- Every **change** (create, update or delete an automation, change an entity, call a service) is first *planned*. The plan is a diff; nothing is changed.
- When Claude applies a plan, **this add-on shows you a confirmation dialog** in Claude Code, with the summary, warnings and diff. Only ticking *Apply this change* and submitting makes the change. Declining discards the plan.
- If the target changed in Home Assistant after the plan was made, nothing is applied.
- Plans are single-use and expire after 15 minutes.

## Configuration

| Option | Required | Description |
| --- | --- | --- |
| `mcp_api_key` | yes | A random secret of at least 32 characters. Claude Code must send it as `Authorization: Bearer <key>`. Generate one (see below). |
| `require_confirmation` | yes (default `true`) | Ask for confirmation in a dialog before every change. Leave this on. |
| `log_level` | yes (default `warning`) | `debug`, `info`, `warning` or `error`. |
| `ha_url` | no | Leave blank. The add-on talks to Home Assistant through the Supervisor, with no token needed. |
| `ha_token` | no | Leave blank unless you set `ha_url`. A long-lived token from an administrator user. |

Generate an API key in **Windows PowerShell**:

```powershell
$b = New-Object byte[] 36; [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b); [Convert]::ToBase64String($b)
```

or on **macOS/Linux**:

```bash
openssl rand -base64 36
```

Paste the result into `mcp_api_key`, save, and start the add-on. The log should end with:

```
Home Assistant MCP server listening on 0.0.0.0:8099/mcp (Home Assistant via Supervisor proxy; confirmation on)
```

## Network

The server listens on port **8099**, path **`/mcp`**. `GET /health` answers without the key, for health checks.

- **Cloudflared add-on** (recommended): point a public hostname at this add-on's **Hostname** (shown on its Info tab, e.g. `http://d05a33d7-ha-mcp-server:8099`; `local-ha-mcp-server` if installed as a local add-on). The host port does not need to be opened.
- **cloudflared somewhere else**: open port 8099 in this add-on's *Network* section and point the tunnel at `http://<home-assistant-ip>:8099`.

Always put a **Cloudflare Access** application with a **Service Auth** policy in front of the hostname. The API key is a second, independent lock, not a replacement for Access.

## Troubleshooting

- *"MCP_API_KEY must be at least 32 characters"*: set `mcp_api_key` and restart.
- *Rejected request without a valid API key*: the key in Claude Code differs from this add-on's key.
- Confirmation dialogs should be answered within about 90 seconds; Cloudflare may close a request that is idle for longer.

---
name: ha-status
description: Check the plugin's connection to Home Assistant through Cloudflare and troubleshoot setup problems (token, Cloudflare Access, tunnel, WebSocket). Use when Home Assistant tools fail, after first install, or when the user asks whether Home Assistant is connected.
---

# Home Assistant connection check

1. Call `ha_status`. If it works, report the version, location, time zone and whether Cloudflare Access is in use, then call `ha_list_areas` to confirm the WebSocket API also works (registry and area tools need it).
2. If a call fails, match the error:

| Error says | Likely cause | Fix |
| --- | --- | --- |
| Missing Home Assistant settings | Plugin options not set | `/plugin configure home-assistant@ha-local`, then restart Claude Code |
| Cloudflare Access redirected to its login page | No or wrong service token, or the Access app has no Service Auth policy | Check the client ID/secret; add a policy with action **Service Auth** that includes the token |
| Cloudflare blocked the request (HTML 403) | WAF rule, Bot Fight Mode or country block | Add a WAF skip rule for the HA hostname or the service token |
| Cloudflare could not reach Home Assistant (502/530 etc.) | Tunnel down or wrong origin | Check the cloudflared add-on/container and the tunnel's public hostname → `http://homeassistant:8123` |
| HTTP 400 from Home Assistant on every request | HA rejects the proxy | Add `use_x_forwarded_for: true` and the tunnel's IP range to `trusted_proxies` under `http:` in configuration.yaml |
| rejected the access token | Token revoked or mistyped | Create a new long-lived token and reconfigure |
| Cloudflare refused the WebSocket connection | WebSockets off, or Access blocks the upgrade | Enable WebSockets in the Cloudflare zone's Network settings; check the Access policy |
| `uv` not found / server fails to start | uv not installed | Install uv (see README) and restart Claude Code |

Never ask the user to paste their token or secret into the chat. They are set only through `/plugin configure`.

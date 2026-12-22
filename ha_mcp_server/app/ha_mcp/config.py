"""Settings for the Home Assistant MCP server.

Sources, in order of precedence:
1. Environment variables (Docker / local use).
2. /data/options.json (Home Assistant add-on options).
3. SUPERVISOR_TOKEN (when running as an add-on, Home Assistant is reached through the
   Supervisor proxy and no long-lived token is needed).

Secrets are never logged or returned by any tool.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

ADDON_OPTIONS = Path("/data/options.json")
SUPERVISOR_URL = "http://supervisor/core"
SUPERVISOR_WS_URL = "ws://supervisor/core/websocket"
MIN_API_KEY_LENGTH = 32


class ConfigError(RuntimeError):
    """Raised when required settings are missing or invalid."""


def _clean(value: object) -> str:
    value = "" if value is None else str(value).strip()
    # An unset ${user_config.x} or ${VAR} can arrive as the literal placeholder text.
    if value.startswith("${") and value.endswith("}"):
        return ""
    return value


def _merged(env: dict[str, str] | None, options_path: Path | None) -> dict[str, str]:
    """Add-on options mapped to env-style names, overridden by real environment variables."""
    values: dict[str, str] = {}
    path = ADDON_OPTIONS if options_path is None else options_path
    if path and path.exists():
        try:
            opts = json.loads(path.read_text())
        except (OSError, ValueError) as exc:
            raise ConfigError(f"Could not read add-on options: {exc}") from exc
        mapping = {
            "ha_url": "HA_URL",
            "ha_token": "HA_TOKEN",
            "mcp_api_key": "MCP_API_KEY",
            "require_confirmation": "MCP_REQUIRE_CONFIRMATION",
            "log_level": "MCP_LOG_LEVEL",
        }
        for opt, name in mapping.items():
            if opt in opts and opts[opt] is not None:
                values[name] = str(opts[opt]).lower() if isinstance(opts[opt], bool) else str(opts[opt])
    for key, val in (os.environ if env is None else env).items():
        if _clean(val):
            values[key] = val
    return values


def _flag(value: str, default: bool) -> bool:
    value = _clean(value).lower()
    if not value:
        return default
    return value not in {"0", "false", "no", "off"}


@dataclass(frozen=True)
class Settings:
    url: str
    token: str = field(repr=False)
    cf_client_id: str = field(default="", repr=False)
    cf_client_secret: str = field(default="", repr=False)
    verify_ssl: bool = True
    timeout: float = 20.0
    ws_url_override: str = ""
    via_supervisor: bool = False

    @property
    def ws_url(self) -> str:
        if self.ws_url_override:
            return self.ws_url_override
        if self.url.startswith("https://"):
            base = "wss://" + self.url[len("https://") :]
        elif self.url.startswith("http://"):
            base = "ws://" + self.url[len("http://") :]
        else:  # pragma: no cover - guarded in from_env
            raise ConfigError(f"Unsupported URL scheme: {self.url}")
        return base + "/api/websocket"

    @property
    def uses_cloudflare_access(self) -> bool:
        return bool(self.cf_client_id and self.cf_client_secret)

    def base_headers(self) -> dict[str, str]:
        """Headers sent on every REST and WebSocket request (Cloudflare Access)."""
        headers: dict[str, str] = {}
        if self.uses_cloudflare_access:
            headers["CF-Access-Client-Id"] = self.cf_client_id
            headers["CF-Access-Client-Secret"] = self.cf_client_secret
        return headers

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None, options_path: Path | None = None) -> "Settings":
        values = _merged(env, options_path)
        url = _clean(values.get("HA_URL")).rstrip("/")
        token = _clean(values.get("HA_TOKEN"))
        supervisor_token = _clean(values.get("SUPERVISOR_TOKEN"))
        cf_id = _clean(values.get("CF_ACCESS_CLIENT_ID"))
        cf_secret = _clean(values.get("CF_ACCESS_CLIENT_SECRET"))

        # Inside the add-on with no explicit URL/token: use the Supervisor proxy.
        if not url and not token and supervisor_token:
            return cls(
                url=SUPERVISOR_URL,
                token=supervisor_token,
                ws_url_override=SUPERVISOR_WS_URL,
                via_supervisor=True,
                timeout=float(_clean(values.get("HA_TIMEOUT")) or 20),
            )

        missing = [name for name, val in (("HA_URL", url), ("HA_TOKEN", token)) if not val]
        if missing:
            raise ConfigError(
                "Missing Home Assistant settings: "
                + ", ".join(missing)
                + ". Set them in the add-on options or environment (or run as an add-on and "
                "leave both blank to use the Supervisor)."
            )
        if not url.startswith(("https://", "http://")):
            raise ConfigError("HA_URL must start with https:// or http://.")
        if bool(cf_id) != bool(cf_secret):
            raise ConfigError(
                "Cloudflare Access needs both the client ID and the client secret, or neither."
            )
        try:
            timeout = float(_clean(values.get("HA_TIMEOUT")) or 20)
        except ValueError as exc:
            raise ConfigError("HA_TIMEOUT must be a number of seconds.") from exc

        return cls(
            url=url,
            token=token,
            cf_client_id=cf_id,
            cf_client_secret=cf_secret,
            verify_ssl=_flag(values.get("HA_VERIFY_SSL", ""), True),
            timeout=timeout,
        )


@dataclass(frozen=True)
class ServerSettings:
    """How the MCP server itself is exposed."""

    transport: str = "stdio"  # "stdio" or "http"
    host: str = "0.0.0.0"
    port: int = 8099
    api_key: str = field(default="", repr=False)
    require_confirmation: bool = True
    log_level: str = "WARNING"

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None, options_path: Path | None = None) -> "ServerSettings":
        values = _merged(env, options_path)
        transport = (_clean(values.get("MCP_TRANSPORT")) or "stdio").lower()
        if transport not in {"stdio", "http"}:
            raise ConfigError("MCP_TRANSPORT must be 'stdio' or 'http'.")
        api_key = _clean(values.get("MCP_API_KEY"))
        if transport == "http" and len(api_key) < MIN_API_KEY_LENGTH:
            raise ConfigError(
                f"MCP_API_KEY must be at least {MIN_API_KEY_LENGTH} characters when serving over HTTP. "
                "Generate one with: python -c \"import secrets; print(secrets.token_urlsafe(32))\""
            )
        try:
            port = int(_clean(values.get("MCP_PORT")) or 8099)
        except ValueError as exc:
            raise ConfigError("MCP_PORT must be a number.") from exc
        level = (_clean(values.get("MCP_LOG_LEVEL")) or "warning").upper()
        if level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            level = "WARNING"
        return cls(
            transport=transport,
            host=_clean(values.get("MCP_HOST")) or "0.0.0.0",
            port=port,
            api_key=api_key,
            require_confirmation=_flag(values.get("MCP_REQUIRE_CONFIRMATION", ""), True),
            log_level=level,
        )

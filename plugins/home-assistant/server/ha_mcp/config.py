"""Settings for the Home Assistant MCP server, read from environment variables.

Claude Code fills these from the plugin's userConfig (see .mcp.json). Secrets are
never logged or returned by any tool.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field


class ConfigError(RuntimeError):
    """Raised when required settings are missing or invalid."""


def _clean(value: str | None) -> str:
    value = (value or "").strip()
    # An unset ${user_config.x} can arrive as the literal placeholder text.
    if value.startswith("${") and value.endswith("}"):
        return ""
    return value


@dataclass(frozen=True)
class Settings:
    url: str
    token: str = field(repr=False)
    cf_client_id: str = field(default="", repr=False)
    cf_client_secret: str = field(default="", repr=False)
    verify_ssl: bool = True
    timeout: float = 20.0

    @property
    def ws_url(self) -> str:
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
    def from_env(cls, env: dict[str, str] | None = None) -> "Settings":
        env = dict(os.environ if env is None else env)
        url = _clean(env.get("HA_URL")).rstrip("/")
        token = _clean(env.get("HA_TOKEN"))
        cf_id = _clean(env.get("CF_ACCESS_CLIENT_ID"))
        cf_secret = _clean(env.get("CF_ACCESS_CLIENT_SECRET"))

        missing = [name for name, val in (("HA_URL", url), ("HA_TOKEN", token)) if not val]
        if missing:
            raise ConfigError(
                "Missing Home Assistant settings: "
                + ", ".join(missing)
                + ". Run `/plugin configure home-assistant@ha-local` and restart Claude Code."
            )
        if not url.startswith(("https://", "http://")):
            raise ConfigError("HA_URL must start with https:// (or http:// on a local network).")
        if bool(cf_id) != bool(cf_secret):
            raise ConfigError(
                "Cloudflare Access needs both the client ID and the client secret, or neither."
            )

        verify = _clean(env.get("HA_VERIFY_SSL")).lower() not in {"0", "false", "no"}
        try:
            timeout = float(_clean(env.get("HA_TIMEOUT")) or 20)
        except ValueError as exc:
            raise ConfigError("HA_TIMEOUT must be a number of seconds.") from exc

        return cls(
            url=url,
            token=token,
            cf_client_id=cf_id,
            cf_client_secret=cf_secret,
            verify_ssl=verify,
            timeout=timeout,
        )

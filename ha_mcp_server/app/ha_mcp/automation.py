"""Light pre-validation of automation configs before they are planned.

Home Assistant does the full schema validation when the config is saved; this catches the
common mistakes early so the plan shown to the user is already sensible.
"""

from __future__ import annotations

import re
from typing import Any

import yaml

AUTOMATION_ID_RE = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")

# (modern key, legacy key) pairs. Home Assistant 2024.10+ prefers the plural forms.
SECTIONS = (("triggers", "trigger"), ("conditions", "condition"), ("actions", "action"))


class AutomationConfigError(ValueError):
    pass


def parse_config(config: dict[str, Any] | str) -> dict[str, Any]:
    if isinstance(config, str):
        try:
            config = yaml.safe_load(config)
        except yaml.YAMLError as exc:
            raise AutomationConfigError(f"Automation YAML does not parse: {exc}") from exc
    if not isinstance(config, dict):
        raise AutomationConfigError("An automation must be a mapping with alias, triggers and actions.")
    return dict(config)


def normalise(config: dict[str, Any] | str, automation_id: str) -> tuple[dict[str, Any], list[str]]:
    """Return (config ready to save, warnings). Raises AutomationConfigError on hard errors."""
    if not AUTOMATION_ID_RE.match(automation_id):
        raise AutomationConfigError(
            "automation_id must be 1-64 letters, digits, '_' or '-' (e.g. 'hallway_motion_light')."
        )
    cfg = parse_config(config)
    warnings: list[str] = []

    if "id" in cfg and str(cfg["id"]) != automation_id:
        raise AutomationConfigError(
            f"The config's id '{cfg['id']}' does not match automation_id '{automation_id}'."
        )

    for modern, legacy in SECTIONS:
        if modern in cfg and legacy in cfg:
            raise AutomationConfigError(f"Use either '{modern}' or '{legacy}', not both.")
        if legacy in cfg:
            cfg[modern] = cfg.pop(legacy)
        if modern in cfg and isinstance(cfg[modern], dict):
            cfg[modern] = [cfg[modern]]

    if not str(cfg.get("alias", "")).strip():
        raise AutomationConfigError("Add an 'alias' (a readable name) to the automation.")
    uses_blueprint = "use_blueprint" in cfg
    if not uses_blueprint and not cfg.get("triggers"):
        raise AutomationConfigError("The automation needs at least one trigger.")
    if not uses_blueprint and not cfg.get("actions"):
        raise AutomationConfigError("The automation needs at least one action.")

    for trig in cfg.get("triggers") or []:
        if isinstance(trig, dict) and "platform" in trig and "trigger" not in trig:
            warnings.append(
                "Triggers use the older 'platform:' key. It still works; 'trigger:' is the current form."
            )
            break

    mode = cfg.get("mode", "single")
    if mode not in {"single", "restart", "queued", "parallel"}:
        raise AutomationConfigError("mode must be single, restart, queued or parallel.")

    if not cfg.get("description"):
        warnings.append("No description set; consider adding one so the automation explains itself.")

    ordered: dict[str, Any] = {"id": automation_id, "alias": cfg.pop("alias")}
    for key in ("description", "mode", "max", "max_exceeded", "variables", "trigger_variables"):
        if key in cfg:
            ordered[key] = cfg.pop(key)
    for modern, _ in SECTIONS:
        if modern in cfg:
            ordered[modern] = cfg.pop(modern)
    cfg.pop("id", None)
    ordered.update(cfg)  # anything else (e.g. blueprint inputs) keeps its place at the end
    return ordered, warnings


def slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    return slug[:64] or "automation"

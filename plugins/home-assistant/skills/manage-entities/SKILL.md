---
name: manage-entities
description: Find, inspect, tidy and control Home Assistant entities: rename, set icons, move to areas, rename entity_ids, enable/disable, hide/show, or turn devices on and off. Every change is shown as a diff and applied only after the user approves. Use for entity clean-ups, audits ("which entities have no area?"), and direct control requests.
argument-hint: "[entities or clean-up to do]"
---

# Manage Home Assistant entities

## Finding and auditing (read-only, no approval needed)

- `ha_search_entities` with `query`, `domain`, `area` and `include_disabled`. Results are capped (default 50); say how many matched in total and offer to narrow the search.
- `ha_get_entity` for full attributes and the registry entry.
- `ha_list_areas` for valid area_ids.
- Typical audits: entities with no area, `unavailable` entities, duplicate-looking names, entities from a removed integration. Present findings as a short table: entity_id, name, area, state, suggested fix.

## Changing entities

Use `ha_plan_entity_update` for registry changes (`name`, `icon`, `area_id`, `new_entity_id`, `disabled`, `hidden`) and `ha_plan_service_call` for control (e.g. `light.turn_off`).

Rules:
1. **One plan per entity.** For a batch, plan each one, then show the user a single table of every change_id with its diff and warnings, and ask for approval of the batch (they may exclude items).
2. **Show the diff and warnings in full** before asking.
3. **Before renaming an entity_id**, check `ha_list_automations` / `ha_get_automation` for references and list anything that would break. Offer to update those automations too (each as its own planned change).
4. **Before disabling**, say that the entity stops updating and drops out of automations.
5. Highlight high-impact services (locks, alarms, covers/garage doors, climate, restarts); the plan's warnings flag these.
6. Apply approved changes one at a time with `ha_apply_change`. If one fails, stop and report it before continuing.
7. Afterwards, confirm with `ha_get_entity` and summarise what changed and how to undo it.

Never apply a change_id the user hasn't approved in this conversation, and never apply all pending changes because of a vague "go ahead" given before the diffs were shown.

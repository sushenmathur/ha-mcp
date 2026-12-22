---
name: plan-automation
description: Plan a Home Assistant automation before building it. Use when the user describes something they want their home to do automatically ("turn the porch light on at sunset", "alert me if the garage is left open") and it is not yet clear which entities, triggers and conditions to use. Read-only; makes no changes.
argument-hint: "[what the automation should do]"
---

# Plan a Home Assistant automation

Goal: turn the request in `$ARGUMENTS` (or the conversation) into a clear, reviewed automation plan. **Do not change anything in Home Assistant in this skill.** Use only the read tools (`ha_status`, `ha_search_entities`, `ha_get_entity`, `ha_list_areas`, `ha_list_services`, `ha_list_automations`, `ha_get_automation`, `ha_get_history`, `ha_render_template`).

## Steps

1. **Check the connection** with `ha_status` if it hasn't been checked this session. Note the time zone; it matters for time and sun triggers.
2. **Find the real entities.** Use `ha_search_entities` by area, domain and keywords. Never guess an entity_id. If several match, list them and ask the user which one.
3. **Understand behaviour** when it matters. Use `ha_get_history` to see how a sensor actually reports (e.g. does the motion sensor go `on`/`off`, how often, does it go `unavailable`?). Use `ha_get_entity` for attributes such as brightness or supported features.
4. **Look for overlap.** Run `ha_list_automations` and open any automation that touches the same entities with `ha_get_automation`. Point out conflicts or duplicates.
5. **Check the actions exist** with `ha_list_services(domain)` and note the fields you'll need.
6. **Test templates** with `ha_render_template` before relying on them.

## Output: the plan

Present it like this, then ask whether to build it:

```
Automation: <alias>
Purpose: <one sentence>
Triggers: <each trigger, with entity_id and state/time>
Conditions: <each condition, or "none">
Actions: <each action, with service and target>
Mode: single | restart | queued | parallel (and why)
Entities used: <entity_id — friendly name — area>
Edge cases: <unavailable sensors, restarts, overlapping triggers, people away, DST>
Conflicts: <existing automations that touch the same entities, or "none found">
Open questions: <anything the user must decide>
```

Then offer: "Shall I build this? I'll show you the exact YAML and diff before anything is saved." If they agree, follow the `build-automation` skill.

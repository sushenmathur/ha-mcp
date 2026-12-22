---
name: build-automation
description: Create or update a Home Assistant automation safely. Writes the YAML, plans the change, shows the diff, and only saves after the user approves. Use when the user asks to build, create, add, change, fix, enable, disable or delete an automation, or approves a plan from plan-automation.
argument-hint: "[automation to build or change]"
---

# Build or change a Home Assistant automation

Every change follows **plan → show → approve → apply → verify**. Never skip the approval step, and never call `ha_apply_change` for a change_id the user has not seen and approved in this conversation.

## 1. Gather what you need

- If there's no agreed plan yet and the request is not trivial, follow the `plan-automation` skill first.
- For an **update**, fetch the current config with `ha_get_automation` and change only what was asked. Keep the existing `id`.
- Confirm every entity_id with `ha_search_entities`. Never invent one.

## 2. Write the YAML

Use the current Home Assistant syntax. See [references/automation-syntax.md](references/automation-syntax.md) for patterns. Always include:
- `alias` (readable name) and a one-line `description`
- `triggers`, optional `conditions`, `actions`
- `mode` chosen deliberately (`restart` for motion lights, `single` for notifications, `queued` when every event must run)

## 3. Plan it

Call `ha_plan_automation_upsert(config=<yaml>, automation_id=<existing id or blank>)`.
- If it returns an error, fix the YAML and plan again. Don't ask the user to fix syntax.
- If it returns `no_change`, tell the user nothing needs saving.

For deletes, use `ha_plan_automation_delete`. To turn an automation on or off, or run it once to test, use `ha_plan_service_call` with `automation.turn_on`, `automation.turn_off` or `automation.trigger`.

## 4. Show the plan and ask

Show the user, in full and unedited:
- the summary and any **warnings**
- the **diff** in a ```diff block (and the final YAML for a new automation)
- the change_id

Then ask plainly: "Apply this change to Home Assistant?" Wait for a clear yes. If they want edits, revise and plan again (the old change_id can be cancelled with `ha_cancel_change`).

## 5. Apply

Call `ha_apply_change(change_id)`. The Home Assistant server then shows the user its own confirmation dialog with the change and diff, and Claude Code may also show a permission prompt; both are expected. Tell the user to approve within about 90 seconds. If the result says `applied: false`, the user declined in the dialog: nothing changed and the plan is discarded, so ask what to change. If it says the target changed since the plan, fetch it again, re-plan, and show the new diff.

## 6. Verify

- `ha_get_automation` to confirm the saved config.
- `ha_list_automations` to confirm it is `on`, and note `last_triggered`.
- Offer a test run (`automation.trigger` via `ha_plan_service_call`, which needs its own approval). Mention that `automation.trigger` skips conditions by default.
- Optionally run `ha_check_config`.

Finish with a short summary: what was saved, the automation_id, and how to undo it.

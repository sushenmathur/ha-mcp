#!/bin/sh
# Forces a permission prompt before any Home Assistant change is applied, even when the
# tool has been added to an allow list. Reads (and ignores) the hook input on stdin.
cat >/dev/null
printf '%s\n' '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"ask","permissionDecisionReason":"This will change your Home Assistant. Approve only if you have reviewed the planned diff for this change_id."}}'

# Home Assistant automation syntax (current)

Home Assistant 2024.10+ uses plural section keys and `trigger:` / `action:` inside items. Older `trigger:`/`condition:`/`action:` sections and `platform:`/`service:` keys still work; the server converts legacy section names automatically.

```yaml
alias: Hallway motion light
description: Light the hallway on motion after dark; off after 2 minutes of no motion
mode: restart
triggers:
  - trigger: state
    entity_id: binary_sensor.hallway_motion
    to: "on"
conditions:
  - condition: sun
    after: sunset
    after_offset: "-00:30:00"
actions:
  - action: light.turn_on
    target:
      entity_id: light.hallway
    data:
      brightness_pct: 60
  - wait_for_trigger:
      - trigger: state
        entity_id: binary_sensor.hallway_motion
        to: "off"
        for: "00:02:00"
  - action: light.turn_off
    target:
      entity_id: light.hallway
```

## Common triggers
| Need | Trigger |
| --- | --- |
| State change | `trigger: state`, `entity_id`, `to`, `from`, `for` |
| Number crosses a level | `trigger: numeric_state`, `above` / `below`, `for` |
| Time of day | `trigger: time`, `at: "07:30:00"` or an input_datetime |
| Sunrise / sunset | `trigger: sun`, `event: sunset`, `offset: "-00:30:00"` |
| Someone arrives / leaves | `trigger: zone`, `entity_id: person.x`, `zone: zone.home`, `event: enter` |
| Every N minutes | `trigger: time_pattern`, `minutes: "/10"` |
| HA starts | `trigger: homeassistant`, `event: start` |
| Template becomes true | `trigger: template`, `value_template: "{{ ... }}"` |

Give a trigger an `id:` when actions need to branch on which one fired (`condition: trigger`, `id: ...`).

## Common conditions
`state`, `numeric_state`, `time` (`after`, `before`, `weekday`), `sun`, `zone`, `template`, and `and` / `or` / `not`.

## Useful actions
- `action: notify.mobile_app_<device>` with `data: { title, message }`
- `choose:` with `conditions` / `sequence` for branching; `if:` / `then:` / `else:` for a single branch
- `delay: "00:05:00"`, `wait_for_trigger`, `wait_template` with `timeout`
- `repeat:` with `count`, `while` or `for_each`
- `variables:` to compute values once

## Good habits
- Quote states that look like booleans or numbers: `to: "on"`.
- Guard against `unavailable`/`unknown` with `not_from` / `not_to` on state triggers.
- Use `for:` to avoid flapping sensors.
- Target by `entity_id` unless the user explicitly wants a whole area or device.
- Remember the time zone from `ha_status` when reasoning about times.

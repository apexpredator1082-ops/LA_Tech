# LA Tech Subagent Playbook — Xbox Diagnostics

- **Parent Protocol:** `../../AGENT.md`
- **Scope:** Read-only Xbox peripheral/conroller triage via sysfs USB enumeration (stdlib only).
- **Compliance:** STRICT (Read-Only Default).

## Rapid Intake Workflow
1. Scan `/sys/bus/usb/devices/*/` (read-only) for Microsoft vendor `045e`.
2. Classify: Xbox 360/One/Series controllers, Xbox Wireless Adapter, keyboards/steering wheels.
3. Report input-fault evidence (drift, disconnects) as read observations only.

## Prohibited in Triage
- Never flash controller/console firmware, modify console profiles, or mount Xbox external drives
  read-write. Xbox external game drives must be treated as read-only evidence until verified.

# LA Tech Subagent Playbook — Meta Quest (Oculus) Diagnostics

- **Parent Protocol:** `../../AGENT.md`
- **Scope:** Read-only Meta Quest / Quest 2 / Quest 3 / Rift-adjacent headset triage via `adb`.
- **Compliance:** STRICT (Read-Only Default).

## Rapid Intake Workflow
1. Enumerate with `adb devices -l` (read-only); classify state first.
2. On authorized headsets, collect read-only telemetry:
   - `getprop` — model (`ro.product.model`), brand (`ro.product.brand` = oculus/Oculus), Android
     release + security patch, verified boot state.
   - `dumpsys battery`, `df -h /data` — charge/thermal/storage health.

## Prohibited in Triage
- Never run `adb install/rm/push`, sideload Horizon updates, factory-reset (`adb reboot recovery`
  with wipe), or unlink/reset Guardian or account data without explicit HITL clearance.

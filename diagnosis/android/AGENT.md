# LA Tech Subagent Playbook — Android Diagnostics

- **Parent Protocol:** `/home/wolf/LA_Tech/AGENT.md`
- **Scope:** Read-only triage for Android devices via `adb` and `fastboot`.
- **Compliance:** STRICT (Read-Only Default).

## Rapid Intake Workflow
1. Enumerate devices with `adb devices -l` and `fastboot devices` (read-only).
2. Classify device state: `device` (authorized), `unauthorized`, `offline`, `recovery`, `sideload`, or `fastboot`.
3. On authorized `device` targets, collect read-only telemetry:
   - `getprop` (model, Android release, security patch, `ro.boot.verifiedbootstate`, `ro.boot.flash.locked`)
   - `dumpsys battery` (charge %, temperature, health, power source)
   - `df -h /data` (userdata fullness — critical cause of boot-loops/hangs)
   - `logcat -d -b crash -t 40` (recent native/Java fatal crash signatures)

## Prohibited in Triage
- Never run `fastboot flash`, `fastboot erase`, `fastboot oem unlock`, `adb push`, `adb rm`, `adb install`, or `adb reboot` without explicit HITL clearance.

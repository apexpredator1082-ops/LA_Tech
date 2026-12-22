# LA Tech Subagent Playbook — Samsung Diagnostics

- **Parent Protocol:** `../../AGENT.md`
- **Scope:** Read-only Samsung-specific triage (Galaxy phones/tablets) via `adb`.
- **Compliance:** STRICT (Read-Only Default).

## Rapid Intake Workflow
1. Enumerate with `adb devices -l` (read-only); classify state first.
2. On authorized devices, collect read-only Samsung telemetry:
   - `getprop` — model/brand (`ro.product.*`), CSC region (`ro.csc.country_code`, `ro.csc.sales_code`), Knox warranty eFuse (`ro.boot.warranty_bit`, `ro.warranty_bit`), verified boot (`ro.boot.verifiedbootstate`).
   - `dumpsys battery` and `df -h /data` (same read-only probes as base Android).
3. Knox warranty bit = `1` means the Knox eFuse is blown — record as WARN and surface to the
   technician; this often precedes warranty-void repairs and explains boot anomalies.

## Prohibited in Triage
- Never run Samsung service-mode code injection, `adb reboot`, `adb push/install/rm`, flash tools
  (Samsung `heimdall` write mode), or any Knox/KnoxCleaner state mutation without HITL clearance.
- Never "repair" a blown Knox fuse state — it is a hardware eFuse and read-only evidence.

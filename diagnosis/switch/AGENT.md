# LA Tech Subagent Playbook — Nintendo Switch Diagnostics

- **Parent Protocol:** `../../AGENT.md`
- **Scope:** Read-only Nintendo Switch / Joy-Con triage via sysfs USB device enumeration (stdlib only).
- **Compliance:** STRICT (Read-Only Default).

## Rapid Intake Workflow
1. Scan `/sys/bus/usb/devices/*/` (read-only) for Nintendo vendor `057e` and NVIDIA Tegra `0955`.
2. Classify console mode: `057e:2000` = normal USB, `0955:7321` = Tegra RCM (recovery/APX),
   `057e:2006/2007/2009` = Joy-Con / Pro Controller inputs.
3. Report battery/boot faults only as read observations; rely on USB signatures.

## Prohibited in Triage
- Never inject RCM payloads (e.g. fusee/TegraRCM payloads) — that mutates console state and is
  forbidden without explicit HITL clearance.
- Never run homebrew installers, NAND dumpers, or firmware flashers on customer consoles.
RCM detection is diagnostic evidence only (console failed to boot into Horizon OS).

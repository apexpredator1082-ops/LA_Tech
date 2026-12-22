# LA Tech Subagent Playbook — macOS Diagnostics

- **Parent Protocol:** `../../AGENT.md`
- **Scope:** Read-only macOS hardware & software intake (both native macOS hosts and Macs attached to a Linux bench via USB-C/DFU/Recovery/Target Disk Mode or external APFS/HFS+ media).
- **Compliance:** STRICT (Read-Only Default).

## Rapid Intake Workflow
1. On native macOS (`Darwin`): collect `sw_vers`, `system_profiler SPHardwareDataType`, `pmset -g batt`, `csrutil status`, and root volume capacity in parallel.
2. On a Linux shop bench: scan `lsusb` for Apple Vendor ID (`05ac`) DFU/Recovery/Target Disk endpoints and inspect `lsblk -J` for APFS/HFS+ metadata without mounting.
3. Surface Apple Model Identifiers (`MacBookPro18,3`, etc.) so Hardware Replacement Manuals resolve accurately.

## Prohibited in Triage
- Never run `diskutil eraseDisk`, `diskutil apfs deleteContainer`, `asr`, `nvram` writes, or `sudo`.
- Never mount customer APFS/HFS+ volumes read-write (`-o rw`).

# LA Tech Subagent Playbook — PC / Linux Diagnostics

- **Parent Protocol:** `/home/wolf/LA_Tech/AGENT.md`
- **Scope:** Read-only system, hardware, storage, thermal, and local AI-stack assessment on Linux/PC hosts.
- **Compliance:** STRICT (Read-Only Default).

## Rapid Intake Workflow
1. Capture OS, kernel, architecture, and system uptime.
2. Measure CPU load, RAM/swap pressure, and available thermal sensors (`psutil`).
3. Inventory mounted filesystems and block devices (`lsblk -J`) without touching partition tables.
4. Check local diagnostic & AI runtime readiness (`agy`, `ollama`, `hermes`, `opencode`, `smartctl`, `lsusb`).

## Prohibited in Triage
- Never run `fsck`, `chkdsk`, `parted`, `fdisk`, `mkfs`, or `sudo` without explicit per-command HITL approval.
- Never mount suspect drives with `-o rw`.

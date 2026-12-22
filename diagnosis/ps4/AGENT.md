# LA Tech Subagent Playbook — PS4 / Console Diagnostics

- **Parent Protocol:** `../../AGENT.md`
- **Scope:** Read-only PlayStation 4 / Slim / Pro (Orbis OS / FreeBSD-derived) bench triage via 3.3V USB-to-TTL UART adapter detection, Sony USB endpoint scan, and read-only SATA 2.5" drive metadata check (`lsblk`).
- **Compliance:** STRICT (Read-Only Default).

## Rapid Intake Workflow
1. Check for 3.3V USB-to-TTL UART adapters (`/dev/ttyUSB*`, `/dev/ttyACM*`, FTDI/CP210x/CH340/PL2303) for read-only Syscon/Southbridge UART readout (`115200 8N1`).
2. Scan `lsusb` for Sony/PlayStation USB endpoints (`054c:`) and flag any USB I/O error (`HALT`).
3. Inspect attached SATA/USB storage metadata via `lsblk -J` without mounting or modifying partitions.
4. Link directly to PS4 hardware replacement manuals (HDMI port, APU thermal paste, PSU, 2.5" HDD/SSD, optical drive).

## Prohibited in Triage
- Never write or flash NOR/Syscon EEPROM without explicit HITL clearance and verified backup dumps.
- Never format or initialize a customer PS4 HDD/SSD before cloning/approval.

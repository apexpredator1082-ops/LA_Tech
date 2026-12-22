# LA Tech Subagent Playbook — PS5 / Console Diagnostics

- **Parent Protocol:** `../../AGENT.md`
- **Scope:** Read-only PlayStation 5 (Orbis OS / FreeBSD-derived) bench triage via 3.3V USB-to-TTL UART adapter detection, USB bus inspection, and hardware replacement manual lookup.
- **Compliance:** STRICT (Read-Only Default).

## Rapid Intake Workflow
1. Enumerate USB-to-TTL UART adapters (`/dev/ttyUSB*`, `/dev/ttyACM*`, FTDI/CP210x/CH340/PL2303) for read-only Southbridge/EMC UART error-code readout (`115200 8N1`).
2. Inspect USB bus (`lsusb`) for Sony/PlayStation peripherals and flag any USB I/O errors immediately (`HALT`).
3. Link directly to PS5 hardware replacement guides (HDMI port, liquid metal, PSU, fan, optical drive, NVMe SSD).

## Prohibited in Triage
- Never write or flash NOR/Southbridge firmware without explicit HITL clearance and verified backup dumps.
- Never apply 5V logic levels to 3.3V PS5 UART pads.

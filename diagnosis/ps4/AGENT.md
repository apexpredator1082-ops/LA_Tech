# LA Tech Subagent Playbook — PS4 (Fat / Slim / Pro) Diagnostics

- **Parent Protocol:** `../../AGENT.md`
- **UI Click:** `PS4 (Slim / Pro)` → `POST /api/triage {"targets": ["ps4"], ...}` → `diagnosis/ps4/triage.py`
- **Required Bench Tools:** `lsusb`, `lsblk`, `smartctl`, `screen` (3.3V USB-to-TTL UART adapter)
- **Compliance:** STRICT (Read-Only Default).

## 1. OS / Firmware & Hardware Revision Check (Always First)
- Identify OS family (`Orbis OS / FreeBSD-derived`), check 3.3V USB-UART bridge (`/dev/ttyUSB*` / `/dev/ttyACM*`), Sony USB endpoints (`054c:*`), and any bench-docked 2.5" SATA/USB PS4 hard drive via `lsblk -J` (read-only, unmounted).

## 2. Client-Reported Issue → Assessment Matrix
| Reported Issue | Targeted Read-Only Checks | What Confirms ≥90% Root Cause |
| :--- | :--- | :--- |
| **No Display / White Light On (WLOD)** | Sony USB check + HDMI inspection | White light solid, no video → damaged HDMI port or Panasonic MN864729 HDMI encoder IC (HITL) |
| **Boot Loop / Safe Mode / Clicking HDD** | `lsblk -J` (docked 2.5" SATA) + read-only `smartctl` | Failing 2.5" SATA HDD (reallocated/pending sectors) or corrupted Orbis system partition → 2.5" SSD upgrade + Safe Mode reinstall (HITL) |
| **Blue Light of Death (BLOD) / No Power** | 3.3V UART Syscon/Southbridge adapter check | Syscon error log isolates PSU vs. APU/RAM vs. Southbridge fault |
| **Overheating / Jet-Engine Fan** | Thermal/fan symptom + model (`CUH-1xxx` / `2xxx` / `7xxx Pro`) | Dried thermal paste + clogged heatsink fins → clean + repaste + thermal pads (HITL) |

## 3. Strict Guardrails & HALT Triggers
- **NEVER** format, initialize, or mount a customer PS4 SATA drive read-write (`-o rw`) — PS4 drives use encrypted partitions that Linux cannot mount and writing destroys save data.
- **NEVER** send write commands over UART (strictly 3.3V TTL read-only).
- **HALT** on USB/SATA I/O errors (`ps4_bus_io`).

## 4. Confidence Gate & Execution Owner
- **≥90% Confidence:** Propose exact fix, ETA, and manual query (`PlayStation 4 HDMI`, `PlayStation 4 hard drive`, `PlayStation 4 thermal paste`).
- **<90% Confidence:** Hold fix proposal; specify next read-only check (e.g., *"Pull 2.5\" SATA drive and check SMART health on bench dock"* or *"Inspect HDMI port pins + encoder filters"*).
- **Execution Owner:**
  - `AI-AUTOMATABLE (post-approval)`: Telemetry/SMART interpretation and customer timeline brief.
  - `HUMAN-IN-THE-LOOP (HITL)`: HDMI port/encoder soldering, 2.5" SSD swap + USB Safe Mode firmware install, thermal paste/fan service, PSU replacement.

## 5. Logging & Feedback Contract
- Every command and SHA-256 hash is appended to `diagnosis/logs/<ticket>.audit.jsonl`.
- Structured checks + AI brief persist exclusively to shop **PostgreSQL (`:5199`)**.

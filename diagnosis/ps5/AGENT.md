# LA Tech Subagent Playbook — PS5 (PlayStation 5) Diagnostics

- **Parent Protocol:** `../../AGENT.md`
- **UI Click:** `PS5` → `POST /api/triage {"targets": ["ps5"], ...}` → `diagnosis/ps5/triage.py`
- **Required Bench Tools:** `lsusb`, `screen` (3.3V USB-to-TTL UART adapter on `/dev/ttyUSB*` or `/dev/ttyACM*`)
- **Compliance:** STRICT (Read-Only Default).

## 1. OS / Firmware & Hardware Revision Check (Always First)
- Identify OS family (`Orbis OS / FreeBSD-derived`) and confirm 3.3V USB-UART bridge readiness (`FTDI 0403`, `CP210x 10c4:ea60`, `CH340 1a86:7523`, `PL2303 067b:2303`) + Sony USB endpoints (`054c:*`).
- Capture PS5 board/chassis revision (`CFI-10xx` / `CFI-11xx` / `CFI-12xx` / `CFI-20xx Slim` / `Pro`) from intake notes or UART readout so part/pinout references match the exact revision.

## 2. Client-Reported Issue → Assessment Matrix
| Reported Issue | Targeted Read-Only Checks | What Confirms ≥90% Root Cause |
| :--- | :--- | :--- |
| **No Display / White Light On (WLOD)** | Sony USB/controller handshake + visual HDMI port inspection | Console boots to solid white light with no video → bent HDMI port pins or failed Panasonic MN864739 HDMI retimer IC (HITL) |
| **No Power / Beep & Instant Off (BLOD)** | 3.3V UART adapter detection (`/dev/ttyUSB*`, `115200 8N1` read-only error-code dump) | UART error codes (`80810001` PSU/rail, `8080110x` SSD controller, `808000xx` APU/RAM) pinpoint exact failing rail/IC |
| **Overheating / Loud Fan / Shutdown** | Thermal shutdown symptom + chassis revision check | Dry/pooled liquid metal spot on APU die or clogged PSU/heatsink vents → liquid metal respread + deep clean (HITL) |
| **USB / Controller Won't Pair** | `lsusb` Sony `054c` endpoint check | Missing USB enumeration on known-good cable → USB-C/USB-A port or Southbridge/USB IC fault |

## 3. Strict Guardrails & HALT Triggers
- **NEVER** send write/erase/flash commands over UART — read-only error-code inspection only (`115200 8N1`).
- **NEVER** use a 5V UART adapter on PS5 (strictly **3.3V TTL** — 5V will destroy the Southbridge).
- **HALT** on USB bus I/O errors or shorted PSU rails.

## 4. Confidence Gate & Execution Owner
- **≥90% Confidence:** Propose exact fix, ETA, and manual query (`PlayStation 5 HDMI`, `PlayStation 5 power supply`, `PlayStation 5 liquid metal`).
- **<90% Confidence:** Hold fix proposal; specify exact next read-only check (e.g., *"Connect 3.3V UART to read Southbridge error log"* or *"Inspect HDMI port pins under microscope"*).
- **Execution Owner:**
  - `AI-AUTOMATABLE (post-approval)`: UART error-code decoding and repair quote scope only.
  - `HUMAN-IN-THE-LOOP (HITL)`: HDMI port/retimer micro-soldering, liquid metal service, PSU swap, M.2/SSD controller work.

## 5. Logging & Feedback Contract
- Every command and SHA-256 hash is appended to `diagnosis/logs/<ticket>.audit.jsonl`.
- Structured checks + AI brief persist exclusively to shop **PostgreSQL (`:5199`)**.

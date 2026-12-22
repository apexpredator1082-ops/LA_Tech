# LA Tech Subagent Playbook — Nintendo Switch (V1 / V2 / Lite / OLED) Diagnostics

- **Parent Protocol:** `../../AGENT.md`
- **UI Click:** `Nintendo Switch` → `POST /api/triage {"targets": ["switch"], ...}` → `diagnosis/switch/triage.py`
- **Required Bench Tools:** sysfs USB enumeration (`/sys/bus/usb`), `lsusb`
- **Compliance:** STRICT (Read-Only Default).

## 1. Hardware / Boot Mode Check (Always First)
- Scan sysfs USB bus for Nintendo VID `057e` (normal Horizon OS / Joy-Con / Pro Controller) and NVIDIA Tegra RCM VID:PID `0955:7321` (Recovery Mode).
- Note exact Switch revision (`V1 HAC-001`, `V2 HAC-001(-01)`, `Lite HDH-001`, `OLED HEG-001`) because power/charging/display hardware differs by revision.

## 2. Client-Reported Issue → Assessment Matrix
| Reported Issue | Targeted Read-Only Checks | What Confirms ≥90% Root Cause |
| :--- | :--- | :--- |
| **Won't Charge / No Power / Black Screen** | sysfs USB check (`0955:7321` RCM vs `057e` vs none) | Stuck in RCM (`0955:7321`) = AutoRCM/eMMC/boot fault; no USB enumeration = USB-C port, M92T36 PD controller, BQ24193 charger IC, or P13USB short (HITL USB-C ammeter check) |
| **No Dock / No HDMI Output** | USB-C port + dock symptom | Console boots handheld but no TV output → damaged USB-C pins or failed PI3USB30532 (P13USB) video filter/mux IC (HITL) |
| **Joy-Con Drift / Rail Disconnect** | `057e` peripheral enumeration | Analog stick module wear or damaged Joy-Con slide rail flex (HITL) |
| **Overheating / Loud Fan** | Thermal symptom + revision | Failed cooling fan or dried thermal paste (HITL) |
| **MicroSD Not Reading** | Intake symptom | Detached/damaged MicroSD card reader FPC connector on motherboard (HITL) |

## 3. Strict Guardrails & HALT Triggers
- **NEVER** inject RCM payloads (`fusee-gelee`, `hekate`, `tegrarcm`) without explicit customer/HITL written authorization.
- **NEVER** run any NAND write or custom firmware tool.
- **HALT** on USB bus I/O errors or shorted USB-C power draw.

## 4. Confidence Gate & Execution Owner
- **≥90% Confidence:** Propose exact fix, ETA, and manual query (`Nintendo Switch USB-C`, `Nintendo Switch Joy-Con joystick`, `Nintendo Switch fan`, `Nintendo Switch LCD`).
- **<90% Confidence:** Hold fix proposal; specify exact next read-only check (e.g., *"Measure USB-C PD negotiation — 5V vs 15V and current draw in amps — with bench USB-C meter"*).
- **Execution Owner:**
  - `AI-AUTOMATABLE (post-approval)`: USB/RCM state triage and customer approval scope.
  - `HUMAN-IN-THE-LOOP (HITL)`: USB-C port / M92T36 / P13USB / BQ24193 micro-soldering, LCD/digitizer swap, Joy-Con stick/rail swap, fan/paste service.

## 5. Logging & Feedback Contract
- Every command and SHA-256 hash is appended to `diagnosis/logs/<ticket>.audit.jsonl`.
- Structured checks + AI brief persist exclusively to shop **PostgreSQL (`:5199`)**.

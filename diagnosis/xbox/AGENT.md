# LA Tech Subagent Playbook — Xbox (One / Series S / Series X) Diagnostics

- **Parent Protocol:** `../../AGENT.md`
- **UI Click:** `Xbox (One / Series)` → `POST /api/triage {"targets": ["xbox"], ...}` → `diagnosis/xbox/triage.py`
- **Required Bench Tools:** sysfs USB enumeration (`/sys/bus/usb`), `lsblk` (for docked Xbox One 2.5" SATA drives)
- **Compliance:** STRICT (Read-Only Default).

## 1. OS / Hardware Revision Check (Always First)
- Identify exact Xbox model from intake (`Xbox One`, `One S`, `One X`, `Series S`, `Series X`) and scan sysfs for Microsoft USB VID `045e` endpoints (controllers, wireless adapters, accessories).

## 2. Client-Reported Issue → Assessment Matrix
| Reported Issue | Targeted Read-Only Checks | What Confirms ≥90% Root Cause |
| :--- | :--- | :--- |
| **No Display / HDMI Dead** | Intake model + visual HDMI port/retimer scope | Bent HDMI pins or failed TDP158 (One X) / NB7NQ621M (Series X/S) HDMI retimer IC (HITL) |
| **No Power / Chime & Shutoff** | Model power architecture check | Internal PSU fault, shorted 12V MOSFET, or ESD/retimer short (HITL bench multimeter check) |
| **E100 / E101 / E102 / E105 / Boot Loop** | Xbox One 2.5" SATA dock (`lsblk`/`smartctl`) or Series NVMe check | Failing internal HDD/SSD or mismatched OSU firmware version (HITL — note Series S/X internal NVMe contains unique console partition!) |
| **Controller / Stick Drift / USB Dead** | sysfs `045e` controller enumeration | Controller enumerates cleanly → analog potentiometer/Hall-effect stick swap or USB-C port (HITL) |
| **Overheating / Loud Fan** | Thermal symptom + model | Dust/dried thermal paste or failed exhaust fan (HITL) |

## 3. Strict Guardrails & HALT Triggers
- **NEVER** wipe or overwrite a Series S/X internal NVMe raw partition — the first 1GB contains console-unique encrypted identity data required for boot (always clone raw sector-for-sector read-only first!).
- **NEVER** mount customer Xbox drives `-o rw`.
- **HALT** on I/O errors when inspecting docked drives.

## 4. Confidence Gate & Execution Owner
- **≥90% Confidence:** Propose exact fix, ETA, and manual query (`Xbox Series X HDMI`, `Xbox One X hard drive`, `Xbox Series X thermal paste`).
- **<90% Confidence:** Hold fix proposal; specify next read-only check (e.g., *"Confirm exact E10x error code on screen"* or *"Inspect HDMI port + retimer ESD diodes under microscope"*).
- **Execution Owner:**
  - `AI-AUTOMATABLE (post-approval)`: Error-code/telemetry triage and quote scope.
  - `HUMAN-IN-THE-LOOP (HITL)`: HDMI/retimer micro-soldering, PSU swap, HDD/NVMe cloning & OSU recovery, thermal paste/fan service, stick replacement.

## 5. Logging & Feedback Contract
- Every command and SHA-256 hash is written to `diagnosis/logs/<ticket>.audit.jsonl`.
- Structured checks + AI brief persist exclusively to shop **PostgreSQL (`:5199`)**.

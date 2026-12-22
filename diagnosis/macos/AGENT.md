# LA Tech Subagent Playbook — macOS Diagnostics

- **Parent Protocol:** `../../AGENT.md`
- **UI Click:** `macOS (Mac)` → `POST /api/triage {"targets": ["macos"], ...}` → `diagnosis/macos/triage.py`
- **Required Bench Tools:** Native macOS (`sw_vers`, `system_profiler`, `pmset`, `csrutil`) OR Linux bench (`lsusb`, `lsblk`)
- **Compliance:** STRICT (Read-Only Default).

## 1. OS / Firmware Version Check (Always First)
- **Native macOS (`Darwin`):** Run `sw_vers` (`ProductVersion`, `BuildVersion`) + `system_profiler SPHardwareDataType` (`Model Identifier`, `Chip` / `Processor Name`).
- **Linux Bench:** Run `lsusb` for Apple VID `05ac` (`1227` DFU, `1281` Recovery/iBoot, `1800` Target Disk Mode, `1905` Apple Silicon / T2 BridgeOS) and `lsblk -J` for APFS/HFS+ partition metadata without mounting.

## 2. Client-Reported Issue → Assessment Matrix
| Reported Issue | Targeted Read-Only Checks | What Confirms ≥90% Root Cause |
| :--- | :--- | :--- |
| **Won't Charge / Battery** | `pmset -g batt` + `system_profiler SPPowerDataType` (native) | Battery percentage/condition `Service Recommended`, 0% on AC, or USB-C PD failure |
| **Boot Loop / OS Crash** | `sw_vers`, `csrutil status`, root volume `disk_usage("/")`, or Linux `lsusb` DFU/Recovery PID | Root APFS volume ≥95% full, SIP tampered, or Mac stuck in `05ac:1227` DFU / `1281` Recovery (BridgeOS/firmware) |
| **No Display / Black Screen** | Linux bench `lsusb` (Target Disk / BridgeOS) or external display test | Mac enumerates on USB-C / external display works → internal LCD/flexgate/backlight fault (HITL) |
| **Overheating / Loud Fan** | `psutil` thermals/CPU + macOS model lookup | Sustained thermal throttling → dust/thermal paste/fan replacement (HITL) |
| **Storage / Data Recovery** | `lsblk -J` APFS/HFS+ inspection (unmounted / `-o ro`) | APFS container visible read-only → route to `data_recovery` pre-flight before any OS reinstall |

## 3. Strict Guardrails & HALT Triggers
- **NEVER** run `diskutil eraseDisk`, `diskutil apfs deleteContainer`, `asr`, `nvram` writes, `bless`, or `sudo`.
- **NEVER** mount customer APFS/HFS+ volumes read-write (`-o rw`).
- **HALT** on USB/block I/O errors or if Mac is in DFU/Recovery with unbacked-up customer data.

## 4. Confidence Gate & Execution Owner
- **≥90% Confidence:** Propose exact fix, ETA, and iFixit/OEM manual query using `Model Identifier` (e.g. `MacBookPro18,3`).
- **<90% Confidence:** Hold fix proposal; specify next read-only check (e.g., *"Boot into macOS Diagnostics or attach via Target Disk Mode / USB-C DFU port"*).
- **Execution Owner:**
  - `AI-AUTOMATABLE (post-approval)`: Software/config diagnostics and timeline briefs only.
  - `HUMAN-IN-THE-LOOP (HITL)`: Display/battery/USB-C board swaps, Apple Configurator 2 DFU Revive/Restore, FileVault unlock, APFS imaging.

## 5. Logging & Feedback Contract
- Every command and SHA-256 output hash is logged to `diagnosis/logs/<ticket>.audit.jsonl`.
- Structured checks + AI brief persist exclusively to shop **PostgreSQL (`:5199`)**.

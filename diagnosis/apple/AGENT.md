# LA Tech Subagent Playbook — Apple / iOS Diagnostics

- **Parent Protocol:** `../../AGENT.md`
- **UI Click:** `iOS (iPhone / iPad)` → `POST /api/triage {"targets": ["ios"], ...}` → `diagnosis/apple/triage.py`
- **Required Bench Tools:** `idevice_id`, `ideviceinfo`, `idevicecrashreport`, `idevicediagnostics`, `usbmuxd`
- **Compliance:** STRICT (Read-Only Default).

## 1. OS / Firmware Version Check (Always First)
- Run `idevice_id -l` to enumerate connected UDID(s), then `ideviceinfo -u <UDID>` to extract `ProductType` (exact model), `ProductVersion` (iOS/iPadOS version), `BuildVersion`, `ActivationState`, and `PasswordProtected`.
- If `idevice_id -l` returns empty, check `lsusb` for Apple VID `05ac` (`1227` DFU / `1281` Recovery) — do **not** guess iOS version when the device is in DFU/Recovery.

## 2. Client-Reported Issue → Assessment Matrix
| Reported Issue | Targeted Read-Only Checks | What Confirms ≥90% Root Cause |
| :--- | :--- | :--- |
| **Won't Charge / Battery** | `ideviceinfo -q com.apple.mobile.battery` (`BatteryCurrentCapacity`, `BatteryIsCharging`, `ExternalConnected`) | `ExternalConnected=false` on known-good cable (Lightning/USB-C port or Tristar/Hydra IC) OR severe capacity/cycle degradation |
| **Boot Loop / Crash** | `ideviceinfo -q com.apple.disk_usage` + `idevicecrashreport` panic-full logs | `/data` ≥95% full (storage-induced boot loop) OR repeating `panic-full` kernel panic string (e.g. `mic1`, `thermalmonitord`, `NAND`) |
| **No Display / Black Screen** | `idevice_id -l` + `ideviceinfo` | Device enumerates cleanly over USB while screen stays dark → confirms board boots; isolate display assembly / backlight filter (HITL) |
| **No Power** | `idevice_id -l` + USB bus check | No USB enumeration + no `05ac` endpoint → requires bench USB ammeter / board-level power rail check (HITL) |
| **Liquid Damage** | Read-only USB enumeration ONLY if already dry | **HALT** if active moisture suspected; never power-cycle wet hardware — immediate HITL ultrasonic/board inspection |

## 3. Strict Guardrails & HALT Triggers
- **NEVER** run `idevicerestore`, `futurerestore`, DFU/recovery flashes, `idevicepair unpair`, or device wipes.
- **HALT** on USB I/O disconnect storms or suspected active liquid damage.
- Never alter pairing records or prompt customer passcode reset without explicit HITL approval.

## 4. Confidence Gate & Execution Owner
- **≥90% Confidence:** Propose exact fix, ETA, and replacement part/manual query (`ProductType` + failed component).
- **<90% Confidence:** Hold fix proposal; specify exact next read-only check (e.g., *"Tap Trust This Computer to unlock `ideviceinfo`"* or *"Measure USB-C draw with bench ammeter"*).
- **Execution Owner:**
  - `AI-AUTOMATABLE (post-approval)`: None for iOS hardware/OS restores — advisory brief + manual lookup only.
  - `HUMAN-IN-THE-LOOP (HITL)`: All screen/battery/charging-port swaps, board-level Tristar/backlight work, DFU restore/update after customer backup approval.

## 5. Logging & Feedback Contract
- Every CLI command and SHA-256 output hash is appended to `diagnosis/logs/<ticket>.audit.jsonl`.
- Structured `DiagnosticCheck` records + AI brief persist exclusively to shop **PostgreSQL (`:5199`)** (`work_orders`, `triage_runs`, `diagnostic_checks`, `ai_briefs`).

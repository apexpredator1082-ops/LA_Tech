# LA Tech Subagent Playbook — Samsung (Galaxy) Diagnostics

- **Parent Protocol:** `../../AGENT.md`
- **UI Click:** `Samsung (Galaxy)` → `POST /api/triage {"targets": ["samsung"], ...}` → `diagnosis/samsung/triage.py`
- **Required Bench Tools:** `adb` (plus `lsusb` for Odin/Download mode detection)
- **Compliance:** STRICT (Read-Only Default).

## 1. OS / Firmware Version Check (Always First)
- Run `adb devices -l` to classify connection state (`device`, `unauthorized`, `offline`).
- On authorized Galaxy device, run `adb -s <serial> shell getprop` to extract `ro.product.model` (e.g. `SM-S916B`), `ro.product.brand`, `ro.build.version.release`, `ro.csc.country_code` / `ro.csc.sales_code` (CSC region), `ro.boot.warranty_bit` / `ro.warranty_bit` (Knox eFuse), and `ro.boot.verifiedbootstate`.

## 2. Client-Reported Issue → Assessment Matrix
| Reported Issue | Targeted Read-Only Checks | What Confirms ≥90% Root Cause |
| :--- | :--- | :--- |
| **Boot Loop / Firmware / Knox** | `getprop` (`warranty_bit`, `verifiedbootstate`, `csc`) + `df -h /data` | `warranty_bit=1` (Knox eFuse blown — custom flash/root history) OR `/data` ≥95% full |
| **Won't Charge / Battery** | `dumpsys battery` (`level`, `temperature`, `health`) | Temp ≥45°C (charging sub-board/thermistor/battery fault) or ≤15% not charging on known-good USB-C PD |
| **No Display / Black Screen** | `adb devices -l` + `getprop` | Galaxy responds over ADB while screen stays dark → Dynamic AMOLED assembly / FPC connector fault (HITL) |
| **Stuck in Download / Odin Mode** | `lsusb` (Samsung VID `04e8`) | Device in Odin/Download mode → corrupted boot/firmware or shorted volume button (HITL) |
| **No Power / Liquid Damage** | Read-only USB probe only if dry | No enumeration → bench USB-C ammeter + charging sub-board / motherboard check (HITL) |

## 3. Strict Guardrails & HALT Triggers
- **NEVER** run `heimdall flash`, Odin writes, service-mode code injection, `adb reboot`, `adb push/install/rm`, or Knox mutation tools.
- **NEVER** attempt to "reset" a blown Knox eFuse (`warranty_bit=1`) — it is a permanent hardware fuse and read-only intake evidence.
- **HALT** on USB I/O errors or active liquid damage.

## 4. Confidence Gate & Execution Owner
- **≥90% Confidence:** Propose exact fix, ETA, and Galaxy model-specific manual/part query (`SM-xxxx` + component).
- **<90% Confidence:** Hold fix proposal; specify exact next read-only check (e.g., *"Accept USB Debugging RSA prompt"* or *"Check USB-C moisture sensor / charging sub-board draw"*).
- **Execution Owner:**
  - `AI-AUTOMATABLE (post-approval)`: Telemetry/Knox evidence brief and quote scope only.
  - `HUMAN-IN-THE-LOOP (HITL)`: AMOLED/battery/USB-C sub-board replacement, data backup, official firmware recovery.

## 5. Logging & Feedback Contract
- Every command and SHA-256 output hash is appended to `diagnosis/logs/<ticket>.audit.jsonl`.
- Structured checks + AI brief persist exclusively to shop **PostgreSQL (`:5199`)**.

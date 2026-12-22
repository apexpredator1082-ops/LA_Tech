# LA Tech Subagent Playbook — Android Diagnostics

- **Parent Protocol:** `../../AGENT.md`
- **UI Click:** `Android` → `POST /api/triage {"targets": ["android"], ...}` → `diagnosis/android/triage.py`
- **Required Bench Tools:** `adb`, `fastboot` (`51-android.rules` udev)
- **Compliance:** STRICT (Read-Only Default).

## 1. OS / Firmware Version Check (Always First)
- Run `adb devices -l` and `fastboot devices` in parallel to classify device state (`device`, `unauthorized`, `offline`, `recovery`, `sideload`, `fastboot`).
- On authorized `device`, run `adb -s <serial> shell getprop` to capture `ro.product.model`, `ro.build.version.release` (Android version), `ro.build.version.security_patch`, `ro.boot.verifiedbootstate`, and `ro.boot.flash.locked`.

## 2. Client-Reported Issue → Assessment Matrix
| Reported Issue | Targeted Read-Only Checks | What Confirms ≥90% Root Cause |
| :--- | :--- | :--- |
| **Won't Charge / Battery** | `dumpsys battery` (`level`, `temperature`, `health`, `AC/USB powered`) | Temp ≥45°C (thermal/PMIC fault), health ≠ Good (`2`), or ≤15% not taking charge on known-good cable |
| **Boot Loop / App Crash** | `df -h /data` + `logcat -d -b crash -t 30` + `verifiedbootstate` | `/data` ≥95% full (userdata exhaustion boot loop), repeating `FATAL EXCEPTION`/`Fatal signal`, or non-green verified boot |
| **No Display / Broken Screen** | `adb devices -l` + `getprop` | ADB responds cleanly while screen is black → board alive; display/OLED assembly replacement (HITL) |
| **Stuck on Logo / Fastboot** | `fastboot devices` | Device enumerates in `fastboot` only → bootloader/partition fault or stuck volume key (HITL) |
| **No Power / Liquid Damage** | `adb` + `fastboot` (only if dry) | No enumeration → USB-C ammeter + board inspection (HITL); **HALT** if wet |

## 3. Strict Guardrails & HALT Triggers
- **NEVER** run `fastboot flash`, `fastboot erase`, `fastboot oem unlock`, `fastboot flashing unlock`, `adb push`, `adb install`, `adb rm`, or `adb reboot` without explicit HITL approval.
- **HALT** on ADB USB I/O errors.
- If state is `unauthorized`, stop and instruct the tech to accept the RSA prompt on-screen (never bypass).

## 4. Confidence Gate & Execution Owner
- **≥90% Confidence:** Propose exact fix, ETA, and part/manual query (`model` + component).
- **<90% Confidence:** Hold fix proposal; specify exact next read-only check (e.g., *"Enable USB Debugging / accept RSA prompt"* or *"Inspect USB-C charging draw"*).
- **Execution Owner:**
  - `AI-AUTOMATABLE (post-approval)`: Read-only crash log triage and customer approval scope.
  - `HUMAN-IN-THE-LOOP (HITL)`: Screen/battery/USB-C port replacement, customer data backup before factory reset, OEM firmware reflash.

## 5. Logging & Feedback Contract
- Every ADB/Fastboot command and SHA-256 hash is written to `diagnosis/logs/<ticket>.audit.jsonl`.
- Structured checks + AI brief persist exclusively to shop **PostgreSQL (`:5199`)**.

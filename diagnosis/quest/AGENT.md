# LA Tech Subagent Playbook — Oculus / Meta Quest VR Diagnostics

- **Parent Protocol:** `../../AGENT.md`
- **UI Click:** `Oculus / Meta Quest VR` → `POST /api/triage {"targets": ["quest"], ...}` → `diagnosis/quest/triage.py`
- **Required Bench Tools:** `adb` (`51-android.rules` udev)
- **Compliance:** STRICT (Read-Only Default).

## 1. OS / Firmware Version Check (Always First)
- Run `adb devices -l` to check authorization state (`device` vs `unauthorized` — RSA prompt must be accepted inside headset).
- Run `adb -s <serial> shell getprop` to capture `ro.product.brand` (`Oculus`/`Meta`), `ro.product.model` (`Quest 2`, `Quest 3`, `Quest 3S`, `Quest Pro`), `ro.build.version.release` (Horizon OS / Android base), `ro.build.version.security_patch`, and `ro.boot.verifiedbootstate`.

## 2. Client-Reported Issue → Assessment Matrix
| Reported Issue | Targeted Read-Only Checks | What Confirms ≥90% Root Cause |
| :--- | :--- | :--- |
| **Won't Charge / Melted USB-C / Battery Drain** | `dumpsys battery` (`level`, `temperature`) | Temp ≥46°C (CRITICAL — charging port/battery pack thermal fault) or ≤15% not charging on known-good USB-C PD (HITL) |
| **Boot Loop / Horizon OS Freeze / Storage Full** | `df -h /data` + `verifiedbootstate` | `/data` ≥95% full (offload games before Horizon OS update) or corrupted OS slot |
| **Black Screen / No Display in Lenses** | `adb devices -l` + `getprop` | ADB responds cleanly while lenses stay dark → proximity sensor blocked, display flex, or LCD/pancake lens assembly fault (HITL) |
| **Controller Drift / Tracking Lost** | Intake symptom + headset model | Controller thumbstick module wear or scratched/disconnected tracking camera flex (HITL) |

## 3. Strict Guardrails & HALT Triggers
- **NEVER** run `adb reboot bootloader`, `fastboot erase/flash`, factory reset, or `adb install/push/rm` without explicit HITL approval.
- **HALT** if USB-C port shows scorching/melting or battery temp ≥46°C — disconnect charger immediately (fire/thermal hazard).

## 4. Confidence Gate & Execution Owner
- **≥90% Confidence:** Propose exact fix, ETA, and manual query (`Meta Quest 3 USB-C`, `Meta Quest 2 battery`, `Meta Quest controller joystick`).
- **<90% Confidence:** Hold fix proposal; specify exact next read-only check (e.g., *"Accept USB debugging RSA prompt inside headset"* or *"Inspect USB-C port pins for heat damage"*).
- **Execution Owner:**
  - `AI-AUTOMATABLE (post-approval)`: Telemetry/storage triage and customer timeline scope.
  - `HUMAN-IN-THE-LOOP (HITL)`: USB-C port/battery/lens/camera/controller hardware replacement, Horizon OS sideload recovery.

## 5. Logging & Feedback Contract
- Every ADB command and SHA-256 hash is appended to `diagnosis/logs/<ticket>.audit.jsonl`.
- Structured checks + AI brief persist exclusively to shop **PostgreSQL (`:5199`)**.

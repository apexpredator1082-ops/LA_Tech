# LA Tech Subagent Playbook — Steam Deck / SteamOS Diagnostics

- **Parent Protocol:** `../../AGENT.md`
- **UI Click:** `Steam Deck` → `POST /api/triage {"targets": ["steam"], ...}` → `diagnosis/steam/triage.py`
- **Required Bench Tools:** `psutil`, Steam local root (`~/.local/share/Steam` / `/home/.steampipe`), `/etc/os-release`
- **Compliance:** STRICT (Read-Only Default).

## 1. OS / Client Version Check (Always First)
- Check `/etc/os-release` for `SteamOS` (Steam Deck / Deck image) and locate Steam client package manifest (`package/steam_client_*.manifest*`) + running Steam process status.

## 2. Client-Reported Issue → Assessment Matrix
| Reported Issue | Targeted Read-Only Checks | What Confirms ≥90% Root Cause |
| :--- | :--- | :--- |
| **Game Crash / Update Failed / Disk Write Error** | `libraryfolders.vdf` free space + `appmanifest_*.acf` integrity (<64 bytes = corrupt) + tail of `logs/*.log` (`DiskWriteFailure`, `Update failed`, `Corrupted`) | <5% or <2GB free space, truncated `.acf` manifest, or repeating `DiskWriteFailure` in logs (check NVMe/MicroSD health before blaming Wi-Fi) |
| **Boot Loop / Stuck on Steam Logo** | Storage fullness + SteamOS immutable rootfs check | Root/home partition 100% full or corrupted SteamOS A/B slot (HITL SteamOS recovery USB) |
| **Overheating / Loud Fan** | Thermal symptom + fan check | Clogged vent/dried paste or failing fan (HITL) |
| **Won't Charge / No Power / Joystick Drift** | Intake symptom + hardware model (LCD vs OLED) | USB-C port/PD IC, battery storage mode, or thumbstick module swap (HITL) |

## 3. Strict Guardrails & HALT Triggers
- **NEVER** modify SteamOS read-only rootfs (`steamos-readonly disable`), delete game libraries, or run Steam "Verify integrity" (mutates state) without explicit HITL approval.
- **HALT** if NVMe/SD exhibits read I/O errors — image read-only first.

## 4. Confidence Gate & Execution Owner
- **≥90% Confidence:** Propose exact fix, ETA, and manual query (`Steam Deck SSD`, `Steam Deck fan`, `Steam Deck joystick`, `Steam Deck battery`).
- **<90% Confidence:** Hold fix proposal; specify exact next read-only check (e.g., *"Check NVMe SMART health via read-only `smartctl`"* or *"Test USB-C PD charger draw at 15V/3A"*).
- **Execution Owner:**
  - `AI-AUTOMATABLE (post-approval)`: Log/manifest/storage analysis and customer quote scope.
  - `HUMAN-IN-THE-LOOP (HITL)`: SteamOS recovery re-image, NVMe/battery/fan/thumbstick/screen replacement, clearing space after customer approval.

## 5. Logging & Feedback Contract
- Every check and SHA-256 hash is logged to `diagnosis/logs/<ticket>.audit.jsonl`.
- Structured checks + AI brief persist exclusively to shop **PostgreSQL (`:5199`)**.

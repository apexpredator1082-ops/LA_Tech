# LA Tech Subagent Playbook — PC (Linux / Windows) Diagnostics

- **Parent Protocol:** `../../AGENT.md`
- **UI Click:** `PC (Linux / Win)` → `POST /api/triage {"targets": ["pc"], ...}` → `diagnosis/pc/triage.py`
- **Required Bench Tools:** `psutil`, `lsblk`, `lsusb`, `lspci`, `smartctl`, `dmidecode`
- **Compliance:** STRICT (Read-Only Default).

## 1. OS / Firmware Version Check (Always First)
- Capture `platform.uname()` (`system`, `release`, `machine`, `node`) and host uptime via `psutil.boot_time()`.
- Record exact OS/kernel version so software vs. hardware recommendations match Linux vs. Windows accurately.

## 2. Client-Reported Issue → Assessment Matrix
| Reported Issue | Targeted Read-Only Checks | What Confirms ≥90% Root Cause |
| :--- | :--- | :--- |
| **Overheating / Loud Fan** | `psutil.sensors_temperatures()` + CPU/RAM load (`psutil.cpu_percent`) | Peak sensor ≥90°C (CRITICAL) or ≥80°C (WARN) → cooling fan/heatsink dust/thermal paste fault (HITL) |
| **Slow / Freezing / Storage Full** | `psutil.virtual_memory()`, `psutil.disk_partitions`/`disk_usage`, `lsblk -J` | RAM ≥92%, mounted volume ≥95% full, or SMART/block I/O errors |
| **Drive Missing / Clicking** | `lsblk -J` (read-only) | `io_error_detected` → **HALT** immediately and route to `data_recovery` pre-flight |
| **USB / Peripheral Dead** | `lsusb` + `lspci` | Missing USB controller or endpoint on bus → port/controller/driver isolation |
| **No Power / No Display** | External bench inspection (if host cannot boot) | Host cannot run local triage → HITL PSU/RAM/GPU/motherboard POST diagnosis |

## 3. Strict Guardrails & HALT Triggers
- **NEVER** run `fsck`, `chkdsk`, `parted`, `fdisk`, `mkfs`, `wipefs`, `dd`, or `sudo` without explicit per-command HITL approval.
- **NEVER** mount suspect drives with `-o rw`.
- **HALT** immediately on `lsblk` I/O errors (`Severity.HALT`) or thermal emergency.

## 4. Confidence Gate & Execution Owner
- **≥90% Confidence:** Propose exact fix, ETA, and part/manual query (SSD, fan/thermal paste, RAM, PSU).
- **<90% Confidence:** Hold fix proposal; specify exact next read-only check (e.g., *"Run read-only `smartctl -a` on suspect NVMe/SATA drive"* or *"Check BIOS/UEFI POST LEDs"*).
- **Execution Owner:**
  - `AI-AUTOMATABLE (post-approval)`: OS/software diagnostics, cleanup plans, and customer quote scope.
  - `HUMAN-IN-THE-LOOP (HITL)`: Hardware swaps (SSD/RAM/fan/thermal paste/PSU/motherboard), OS reinstall, drive cloning.

## 5. Logging & Feedback Contract
- Every command and SHA-256 hash is written to `diagnosis/logs/<ticket>.audit.jsonl`.
- Structured checks + AI brief persist exclusively to shop **PostgreSQL (`:5199`)**.

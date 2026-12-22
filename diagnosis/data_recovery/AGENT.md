# LA Tech Subagent Playbook — Data Recovery Pre-Flight Diagnostics

- **Parent Protocol:** `../../AGENT.md` (Sections 2 & 4 — ZERO-DESTRUCTION MANDATE)
- **UI Click:** `Data Recovery` → `POST /api/triage {"targets": ["data_recovery"], "source_path": ..., "dest_path": ..., "expected_id": ...}` → `diagnosis/data_recovery/triage.py`
- **Required Bench Tools:** `lsblk`, `sha256sum`, `ddrescue`, `smartctl`, `dmesg`
- **Compliance:** STRICT — **HALT-FIRST SAFETY PROTOCOL**.

## 1. Media Identity & Environment Check (Always First)
- Verify read-only recovery tooling (`lsblk`, `sha256sum`, `ddrescue`, `smartctl`).
- Scan kernel log (`dmesg --level=err,crit,alert,emerg`) for active I/O error / bad-sector / link-reset signatures.
- Enumerate block devices via `lsblk -J -b` (`NAME,PATH,SIZE,TYPE,FSTYPE,MOUNTPOINT,UUID,MODEL,SERIAL`) — **never mount**.

## 2. Client-Reported Issue → Pre-Flight Verification Matrix
| Reported Issue | Mandatory Read-Only Pre-Flight Checks | What Triggers Immediate HALT |
| :--- | :--- | :--- |
| **Drive Clicking / Mechanical Noise** | `dmesg` I/O check + `lsblk -J` (minimal power-on time!) | Any I/O error or physical clicking → **HALT** immediately; do NOT repeatedly power-cycle (cleanroom / head-swap escalation) |
| **Drive Not Detected / Corrupted Partition** | `lsblk -J` + identifier verification (`expected_id` vs UUID/serial/SHA-256) | Target UUID/serial/hash mismatch (`AGENT.md` §4.2) → **HALT** immediately |
| **Disk Image Verification / Cloning Prep** | `sha256_file` on image + `check_destination_capacity` (`>= 1.5x` source size) | Destination free space `< 1.5x` source volume (`AGENT.md` §4.3) or missing destination → **HALT** immediately |

## 3. Strict Guardrails & HALT Triggers (NON-NEGOTIABLE)
- **NEVER** perform recovery, carving, or repair directly on original source media — ONLY on an isolated, SHA-256-verified clone/image.
- **NEVER** run `fsck`, `chkdsk`, `dd`, `mkfs`, `wipefs`, `parted`, `fdisk`, or `mount -o rw`.
- **NEVER** auto-execute `ddrescue` — output display-only HITL imaging command template (`ddrescue -f -n <src> <img_out> <mapfile>`) for explicit human approval.
- Keep recovery staging directories quarantined off SMB/NFS shares and desktop indexers.

## 4. Confidence Gate & Execution Owner
- **≥90% Confidence:** Only after source identity, I/O stability, and ≥1.5× isolated destination capacity are all verified GREEN, propose exact imaging/recovery plan and ETA (typically 24–72 hrs).
- **<90% Confidence or ANY HALT Trigger:** Hold all recovery execution; report exact HALT condition and required HITL intervention.
- **Execution Owner:**
  - `AI-AUTOMATABLE (post-approval)`: Read-only pre-flight validation, hash verification, and customer timeline/risk brief only.
  - `HUMAN-IN-THE-LOOP (HITL)`: **100% of physical drive handling, `ddrescue` imaging, file carving, and cleanroom escalation.**

## 5. Logging & Feedback Contract
- Every command, target path, and SHA-256 checksum is immutably logged to `diagnosis/logs/<ticket>.audit.jsonl`.
- Structured pre-flight checks + AI brief persist exclusively to shop **PostgreSQL (`:5199`)**.

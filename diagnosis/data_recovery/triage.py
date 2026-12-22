"""Read-only Data Recovery pre-flight validation per AGENT.md Section 2 & 4."""

from __future__ import annotations

import json
import shutil
import stat
import subprocess
from pathlib import Path

from diagnosis.core.audit import AuditLogger
from diagnosis.core.models import DiagnosticCheck, Severity
from diagnosis.core.safety import (
    MIN_RECOVERY_SPACE_FACTOR,
    check_destination_capacity,
    has_io_error_text,
    run_readonly,
    sha256_file,
)

CATEGORY = "data_recovery"


def _flatten_blockdevices(devices: list[dict[str, object]]) -> list[dict[str, object]]:
    """Flatten nested lsblk children into a single list."""
    flat: list[dict[str, object]] = []
    for dev in devices:
        flat.append(dev)
        children = dev.get("children")
        if isinstance(children, list):
            flat.extend(_flatten_blockdevices(children))
    return flat


def run_recovery_preflight(
    audit: AuditLogger,
    source_path: str | None = None,
    dest_path: str | None = None,
    expected_id: str | None = None,
) -> list[DiagnosticCheck]:
    """Run read-only data-recovery pre-flight checks and halt validations."""
    checks: list[DiagnosticCheck] = []

    tools = {name: shutil.which(name) for name in ("lsblk", "sha256sum", "ddrescue", "smartctl")}
    missing = [name for name, p in tools.items() if not p]
    checks.append(
        DiagnosticCheck(
            name="recovery_tooling",
            category=CATEGORY,
            check_type="safety",
            status=Severity.OK if not missing else Severity.WARN,
            summary=f"Recovery tools ready: {', '.join(k for k, v in tools.items() if v) or 'none'}",
            details={"tools": tools, "missing": missing},
            recommendation=f"Install optional imaging/SMART tools if working with raw disks: {', '.join(missing)}."
            if missing
            else None,
        )
    )

    # Check kernel log read-only for I/O errors when accessible
    dmesg_bin = shutil.which("dmesg")
    if dmesg_bin:
        try:
            dmesg_res = run_readonly([dmesg_bin, "--level=err,crit,alert,emerg"], audit=audit, category=CATEGORY, timeout=4)
            if dmesg_res.exit_code == 0 and has_io_error_text(dmesg_res.stdout):
                checks.append(
                    DiagnosticCheck(
                        name="recovery_kernel_io_scan",
                        category=CATEGORY,
                        check_type="hardware",
                        status=Severity.HALT,
                        summary="Kernel log contains hardware I/O error or bad-sector markers.",
                        details={"sample": dmesg_res.stdout.splitlines()[-10:]},
                        recommendation="HALT per AGENT.md Section 4.1: inspect hardware/cables before proceeding.",
                    )
                )
        except (subprocess.TimeoutExpired, OSError):
            pass

    # Inspect block devices if lsblk is available
    flat_devs: list[dict[str, object]] = []
    lsblk_bin = tools.get("lsblk")
    if lsblk_bin:
        try:
            blk_res = run_readonly(
                [lsblk_bin, "-J", "-b", "-o", "NAME,PATH,SIZE,TYPE,FSTYPE,MOUNTPOINT,UUID,MODEL,SERIAL"],
                audit=audit,
                category=CATEGORY,
                timeout=4,
            )
            if blk_res.io_error_detected:
                checks.append(
                    DiagnosticCheck(
                        name="recovery_lsblk_scan",
                        category=CATEGORY,
                        check_type="hardware",
                        status=Severity.HALT,
                        summary="I/O error detected while listing block devices.",
                        details={"stderr": blk_res.stderr.strip()},
                    )
                )
                return checks
            if blk_res.exit_code == 0 and blk_res.stdout.strip():
                flat_devs = _flatten_blockdevices(json.loads(blk_res.stdout).get("blockdevices", []))
        except (subprocess.TimeoutExpired, json.JSONDecodeError, OSError):
            flat_devs = []

    if not source_path:
        checks.append(
            DiagnosticCheck(
                name="recovery_preflight_scope",
                category=CATEGORY,
                check_type="safety",
                status=Severity.OK,
                summary="Baseline pre-flight environment checked (no source image/volume specified yet).",
                details={"detected_block_devices": len(flat_devs)},
                recommendation="Pass --source <image_or_dev>, --dest <dir>, and --expected-id <uuid_or_hash> for full ticket validation.",
            )
        )
        return checks

    src = Path(source_path)
    if not src.exists():
        checks.append(
            DiagnosticCheck(
                name="recovery_source_exists",
                category=CATEGORY,
                check_type="safety",
                status=Severity.HALT,
                summary=f"Source path not found: {source_path}",
                recommendation="HALT per AGENT.md Section 4.2: verify source path/identifier.",
            )
        )
        return checks

    src_stat = src.stat()
    is_block = stat.S_ISBLK(src_stat.st_mode)
    source_bytes = 0
    matched_dev: dict[str, object] | None = None

    if is_block:
        for dev in flat_devs:
            if str(dev.get("path")) == str(src) or f"/dev/{dev.get('name')}" == str(src):
                matched_dev = dev
                try:
                    source_bytes = int(dev.get("size") or 0)
                except (TypeError, ValueError):
                    source_bytes = 0
                break
        details_iso: dict[str, object] = {"block_device": matched_dev or {"path": str(src)}}
        if dest_path:
            out_img = Path(dest_path) / f"{audit.ticket_id}.img"
            out_map = Path(dest_path) / f"{audit.ticket_id}.mapfile"
            details_iso["hitl_imaging_template"] = f"ddrescue -f -n {src} {out_img} {out_map}"
            details_iso["quarantine_note"] = "Display-only HITL template (never auto-executed). Keep destination quarantined off network shares."
        checks.append(
            DiagnosticCheck(
                name="recovery_source_isolation",
                category=CATEGORY,
                check_type="safety",
                status=Severity.WARN,
                summary=f"Source '{source_path}' is a raw block device — only clone/read-only inspection allowed.",
                details=details_iso,
                recommendation="Never perform file carving/repair directly on source media; image to isolated destination first (HITL required).",
            )
        )
    elif src.is_file():
        source_bytes = src_stat.st_size
        checksum = sha256_file(src, audit=audit, ticket_id=audit.ticket_id, category=CATEGORY)
        checks.append(
            DiagnosticCheck(
                name="recovery_source_hash",
                category=CATEGORY,
                check_type="safety",
                status=Severity.OK,
                summary=f"Verified image '{src.name}' ({source_bytes} bytes) | SHA-256: {checksum[:16]}...",
                details={"path": str(src), "size_bytes": source_bytes, "sha256": checksum},
            )
        )
        if expected_id:
            matches = checksum.lower().startswith(expected_id.lower()) or expected_id in src.name
            checks.append(
                DiagnosticCheck(
                    name="recovery_identifier_match",
                    category=CATEGORY,
                    check_type="safety",
                    status=Severity.OK if matches else Severity.HALT,
                    summary="Image identifier/checksum matches pre-flight checklist."
                    if matches
                    else f"Identifier mismatch: expected '{expected_id}', got SHA-256 '{checksum[:16]}...'.",
                    details={"expected_id": expected_id, "sha256": checksum},
                    recommendation=None if matches else "HALT per AGENT.md Section 4.2: confirm image identity.",
                )
            )

    if is_block and expected_id:
        candidates = {
            str(matched_dev.get(k, "")).lower()
            for k in ("uuid", "serial", "model", "name", "path")
            if matched_dev and matched_dev.get(k)
        }
        matches = expected_id.lower() in candidates
        checks.append(
            DiagnosticCheck(
                name="recovery_identifier_match",
                category=CATEGORY,
                check_type="safety",
                status=Severity.OK if matches else Severity.HALT,
                summary="Block device identifier matches pre-flight checklist."
                if matches
                else f"Target identifier mismatch for '{source_path}' (expected '{expected_id}').",
                details={"expected_id": expected_id, "observed_identifiers": sorted(candidates)},
                recommendation=None if matches else "HALT per AGENT.md Section 4.2: verify drive/UUID before continuing.",
            )
        )

    if dest_path:
        dest = Path(dest_path)
        if not dest.exists():
            checks.append(
                DiagnosticCheck(
                    name="recovery_destination_capacity",
                    category=CATEGORY,
                    check_type="safety",
                    status=Severity.HALT,
                    summary=f"Destination directory does not exist: {dest_path}",
                    recommendation="HALT per AGENT.md Section 4.3/4.4: verify destination storage path.",
                )
            )
        elif source_bytes > 0:
            ok, free_b, req_b = check_destination_capacity(source_bytes, dest)
            checks.append(
                DiagnosticCheck(
                    name="recovery_destination_capacity",
                    category=CATEGORY,
                    check_type="safety",
                    status=Severity.OK if ok else Severity.HALT,
                    summary=(
                        f"Destination capacity OK: {free_b / (1024**3):.2f} GiB free >= "
                        f"{MIN_RECOVERY_SPACE_FACTOR}x required ({req_b / (1024**3):.2f} GiB)."
                        if ok
                        else f"Insufficient destination space: {free_b / (1024**3):.2f} GiB free < "
                        f"{MIN_RECOVERY_SPACE_FACTOR}x required ({req_b / (1024**3):.2f} GiB)."
                    ),
                    details={"free_bytes": free_b, "required_bytes": int(req_b), "source_bytes": source_bytes},
                    recommendation=None if ok else "HALT per AGENT.md Section 4.3: destination storage below 1.5x source size.",
                )
            )

    return checks

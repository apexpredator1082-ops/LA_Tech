"""Read-only Data Recovery pre-flight validation per AGENT.md Section 2 & 4."""

from __future__ import annotations

import json
import shutil
import stat
from pathlib import Path

from diagnosis.core.audit import AuditLogger
from diagnosis.core.models import DiagnosticCheck, Severity
from diagnosis.core.safety import (
    CommandTimeoutError,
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


def _check_kernel_io(audit: AuditLogger) -> DiagnosticCheck | None:
    dmesg_bin = shutil.which("dmesg")
    if not dmesg_bin:
        return None
    try:
        dmesg_res = run_readonly([dmesg_bin, "--level=err,crit,alert,emerg"], audit=audit, category=CATEGORY, timeout=4)
        if dmesg_res.exit_code == 0 and has_io_error_text(dmesg_res.stdout):
            return DiagnosticCheck(
                name="recovery_kernel_io_scan",
                category=CATEGORY,
                check_type="hardware",
                status=Severity.HALT,
                summary="Kernel log contains hardware I/O error or bad-sector markers.",
                details={"sample": dmesg_res.stdout.splitlines()[-10:]},
                recommendation="HALT per AGENT.md Section 4.1: inspect hardware/cables before proceeding.",
            )
    except (CommandTimeoutError, OSError):
        pass
    return None


def _scan_block_devices(lsblk_bin: str | None, audit: AuditLogger) -> tuple[list[dict[str, object]], DiagnosticCheck | None]:
    if not lsblk_bin:
        return [], None
    try:
        blk_res = run_readonly(
            [lsblk_bin, "-J", "-b", "-o", "NAME,PATH,SIZE,TYPE,FSTYPE,MOUNTPOINT,UUID,MODEL,SERIAL"],
            audit=audit,
            category=CATEGORY,
            timeout=4,
        )
        if blk_res.io_error_detected:
            return [], DiagnosticCheck(
                name="recovery_lsblk_scan",
                category=CATEGORY,
                check_type="hardware",
                status=Severity.HALT,
                summary="I/O error detected while listing block devices.",
                details={"stderr": blk_res.stderr.strip()},
            )
        if blk_res.exit_code == 0 and blk_res.stdout.strip():
            return _flatten_blockdevices(json.loads(blk_res.stdout).get("blockdevices", [])), None
    except (CommandTimeoutError, json.JSONDecodeError, OSError):
        pass
    return [], None


def _inspect_block_source(
    src: Path,
    source_path: str,
    dest_path: str | None,
    expected_id: str | None,
    flat_devs: list[dict[str, object]],
    audit: AuditLogger,
) -> tuple[list[DiagnosticCheck], int]:
    checks: list[DiagnosticCheck] = []
    matched_dev = next(
        (d for d in flat_devs if str(d.get("path")) == str(src) or f"/dev/{d.get('name')}" == str(src)),
        None,
    )
    try:
        source_bytes = int(matched_dev.get("size") or 0) if matched_dev else 0
    except (TypeError, ValueError):
        source_bytes = 0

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

    if expected_id:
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
    return checks, source_bytes


def _inspect_file_source(
    src: Path,
    source_bytes: int,
    expected_id: str | None,
    audit: AuditLogger,
) -> list[DiagnosticCheck]:
    checksum = sha256_file(src, audit=audit, ticket_id=audit.ticket_id, category=CATEGORY)
    checks = [
        DiagnosticCheck(
            name="recovery_source_hash",
            category=CATEGORY,
            check_type="safety",
            status=Severity.OK,
            summary=f"Verified image '{src.name}' ({source_bytes} bytes) | SHA-256: {checksum[:16]}...",
            details={"path": str(src), "size_bytes": source_bytes, "sha256": checksum},
        )
    ]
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
    return checks


def _check_destination(dest_path: str, source_bytes: int) -> DiagnosticCheck | None:
    dest = Path(dest_path)
    if not dest.exists():
        return DiagnosticCheck(
            name="recovery_destination_capacity",
            category=CATEGORY,
            check_type="safety",
            status=Severity.HALT,
            summary=f"Destination directory does not exist: {dest_path}",
            recommendation="HALT per AGENT.md Section 4.3/4.4: verify destination storage path.",
        )
    if source_bytes <= 0:
        return None
    ok, free_b, req_b = check_destination_capacity(source_bytes, dest)
    return DiagnosticCheck(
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


def _check_recovery_tooling() -> tuple[dict[str, str | None], DiagnosticCheck]:
    tools = {name: shutil.which(name) for name in ("lsblk", "sha256sum", "ddrescue", "smartctl")}
    missing = [name for name, p in tools.items() if not p]
    present = [k for k, v in tools.items() if v]
    chk = DiagnosticCheck(
        name="recovery_tooling",
        category=CATEGORY,
        check_type="safety",
        status=Severity.OK if not missing else Severity.WARN,
        summary=f"Recovery tools ready: {', '.join(present) or 'none'}",
        details={"tools": tools, "missing": missing},
        recommendation=f"Install optional imaging/SMART tools if working with raw disks: {', '.join(missing)}."
        if missing
        else None,
    )
    return tools, chk


def run_recovery_preflight(
    audit: AuditLogger,
    source_path: str | None = None,
    dest_path: str | None = None,
    expected_id: str | None = None,
) -> list[DiagnosticCheck]:
    """Run read-only data-recovery pre-flight checks and halt validations."""
    tools, tooling_chk = _check_recovery_tooling()
    checks: list[DiagnosticCheck] = [tooling_chk]

    io_chk = _check_kernel_io(audit)
    if io_chk is not None:
        checks.append(io_chk)

    flat_devs, blk_halt = _scan_block_devices(tools.get("lsblk"), audit)
    if blk_halt is not None:
        checks.append(blk_halt)
        return checks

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
    source_bytes = 0
    if stat.S_ISBLK(src_stat.st_mode):
        blk_checks, source_bytes = _inspect_block_source(src, source_path, dest_path, expected_id, flat_devs, audit)
        checks.extend(blk_checks)
    elif src.is_file():
        source_bytes = src_stat.st_size
        checks.extend(_inspect_file_source(src, source_bytes, expected_id, audit))

    if dest_path:
        dest_chk = _check_destination(dest_path, source_bytes)
        if dest_chk is not None:
            checks.append(dest_chk)

    return checks

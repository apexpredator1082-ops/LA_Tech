"""Read-only execution guardrails, SHA-256 verification, and halt checks per AGENT.md."""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess  # nosec B404
from dataclasses import dataclass
from pathlib import Path

from diagnosis.core.audit import AuditLogger
from diagnosis.core.models import AuditEntry

CommandTimeoutError = subprocess.TimeoutExpired

# Commands strictly prohibited under AGENT.md Core Directives & Prohibited Maneuvers.
FORBIDDEN_BINARIES: frozenset[str] = frozenset(
    {
        "rm",
        "rmdir",
        "dd",
        "mkfs",
        "mke2fs",
        "mkswap",
        "fdisk",
        "gdisk",
        "cfdisk",
        "parted",
        "sfdisk",
        "wipefs",
        "shred",
        "fsck",
        "e2fsck",
        "chkdsk",
        "sudo",
        "su",
        "doas",
        "format",
        "diskpart",
        "truncate",
    }
)

# Subcommand / flag patterns that indicate state mutation or prohibited elevation.
FORBIDDEN_TOKENS: tuple[str, ...] = (
    "rw",
    "-o rw",
    "--read-write",
    "flash",
    "erase",
    "format",
    "oem unlock",
    "flashing unlock",
    "reboot",
    "shutdown",
    "install",
    "uninstall",
    "push",
    "rm",
)

IO_ERROR_MARKERS: tuple[str, ...] = (
    "input/output error",
    "i/o error",
    "bad sector",
    "medium error",
    "unrecovered read error",
    "device disconnected",
    "no such device",
)

# Word-boundary matcher for FORBIDDEN_TOKENS — enforced in validate_readonly_command so
# multi-token destructive patterns (`fastboot oem unlock`, `flashing unlock`) are caught
# even when each individual token is not a standalone adb/fastboot subcommand.
# Longest-first alternation keeps matched markers precise ("oem unlock", not "unlock").
# Trailing boundary excludes only [a-z0-9-]: underscore counts as a boundary so
# `fastboot flashing unlock_critical` still matches the `flashing unlock` token.
_FORBIDDEN_TOKEN_RE = re.compile(
    r"(?<![\w-])(" + "|".join(re.escape(t) for t in sorted(FORBIDDEN_TOKENS, key=len, reverse=True)) + r")(?![a-z0-9-])"
)

MIN_RECOVERY_SPACE_FACTOR = 1.5


class SafetyViolationError(RuntimeError):
    """Raised when a command violates AGENT.md read-only or zero-destruction rules."""


@dataclass(frozen=True)
class CommandResult:
    """Result of an audited read-only command execution."""

    command: list[str]
    exit_code: int
    stdout: str
    stderr: str
    output_sha256: str
    io_error_detected: bool


def validate_readonly_command(cmd: list[str]) -> None:
    """Reject empty, destructive, privilege-escalating, or write-flagged commands."""
    if not cmd:
        raise SafetyViolationError("Empty command is not permitted.")

    binary = Path(cmd[0]).name.lower()
    if binary in FORBIDDEN_BINARIES or any(binary.startswith(prefix) for prefix in ("mkfs.", "fsck.")):
        raise SafetyViolationError(f"Prohibited binary '{binary}' blocked by AGENT.md Zero-Destruction Mandate.")

    joined_lower = " ".join(cmd).lower()
    if binary == "mount" and "-o rw" in joined_lower:
        raise SafetyViolationError("Mounting with write permissions (-o rw) is strictly forbidden.")

    for arg in cmd[1:]:
        arg_lower = arg.lower()
        if arg_lower in {"-o rw", "--read-write", "rw"}:
            raise SafetyViolationError(f"Prohibited write option '{arg}' blocked by AGENT.md.")
        if binary in {"adb", "fastboot"} and arg_lower in {"flash", "erase", "format", "push", "rm", "reboot"}:
            raise SafetyViolationError(f"Prohibited {binary} subcommand '{arg}' blocked in read-only mode.")

    # Multi-token destructive patterns (AGENT.md Prohibited Maneuvers):
    # catches `fastboot oem unlock`, `flashing unlock`, `-o rw` variants not matched above,
    # and any word-boundary occurrence of FORBIDDEN_TOKENS anywhere in the joined command.
    token_match = _FORBIDDEN_TOKEN_RE.search(joined_lower)
    if token_match:
        raise SafetyViolationError(
            f"Prohibited pattern '{token_match.group(1)}' blocked by AGENT.md Zero-Destruction Mandate."
        )


def sha256_bytes(data: bytes) -> str:
    """Compute SHA-256 hex digest for in-memory bytes."""
    return hashlib.sha256(data).hexdigest()


def sha256_file(
    path: Path,
    audit: AuditLogger | None = None,
    ticket_id: str = "manual",
    category: str = "data_recovery",
    chunk_size: int = 1024 * 1024,
) -> str:
    """Stream-compute SHA-256 of a file in read-only mode and optionally audit it."""
    target = Path(path)
    digest = hashlib.sha256()
    with open(target, "rb") as fh:
        while chunk := fh.read(chunk_size):
            digest.update(chunk)
    checksum = digest.hexdigest()
    if audit is not None:
        audit.record(
            AuditEntry(
                ticket_id=ticket_id,
                category=category,
                action="sha256_file",
                target_path=str(target),
                sha256=checksum,
                note=f"size_bytes={target.stat().st_size}",
            )
        )
    return checksum


def has_io_error_text(text: str) -> bool:
    """Return True if output contains hardware I/O error or disconnect signatures."""
    lowered = text.lower()
    return any(marker in lowered for marker in IO_ERROR_MARKERS)


def run_readonly(
    cmd: list[str],
    audit: AuditLogger,
    category: str,
    target_path: str | None = None,
    timeout: int = 15,
) -> CommandResult:
    """Validate, execute, hash output, and audit-log a read-only command."""
    try:
        validate_readonly_command(cmd)
    except SafetyViolationError as exc:
        audit.record(
            AuditEntry(
                ticket_id=audit.ticket_id,
                category=category,
                action="command_blocked",
                command=cmd,
                target_path=target_path,
                blocked=True,
                note=str(exc),
            )
        )
        raise

    proc = subprocess.run(  # nosec B603 # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",  # degraded drives / dmesg can emit non-UTF-8 bytes
        timeout=timeout,
        check=False,
        shell=False,
    )
    combined = f"{proc.stdout}\n{proc.stderr}"
    digest = sha256_bytes(combined.encode("utf-8", errors="replace"))
    io_err = has_io_error_text(combined)

    audit.record(
        AuditEntry(
            ticket_id=audit.ticket_id,
            category=category,
            action="command_exec",
            command=cmd,
            target_path=target_path,
            exit_code=proc.returncode,
            sha256=digest,
            note="io_error_detected=true" if io_err else None,
        )
    )
    return CommandResult(
        command=cmd,
        exit_code=proc.returncode,
        stdout=proc.stdout,
        stderr=proc.stderr,
        output_sha256=digest,
        io_error_detected=io_err,
    )


def check_destination_capacity(source_bytes: int, dest_path: Path) -> tuple[bool, int, float]:
    """Check whether destination has at least 1.5x source_bytes free.

    Returns (ok, free_bytes, required_bytes).
    """
    usage = shutil.disk_usage(dest_path)
    required = source_bytes * MIN_RECOVERY_SPACE_FACTOR
    return (usage.free >= required, usage.free, required)

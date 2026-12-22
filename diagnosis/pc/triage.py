"""Read-only PC / Linux hardware, storage, and AI tooling diagnostics."""

from __future__ import annotations

import json
import platform
import shutil
import socket
import subprocess
import time

import psutil

from diagnosis.core.audit import AuditLogger
from diagnosis.core.models import AuditEntry, DiagnosticCheck, Severity
from diagnosis.core.safety import run_readonly

CATEGORY = "pc"
AI_TOOLS = ("agy", "ollama", "hermes", "opencode")
HW_TOOLS = ("lsblk", "lsusb", "lspci", "smartctl", "dmidecode")


def _probe_tcp(host: str, port: int, timeout: float = 0.6) -> bool:
    """Read-only TCP connect probe for local service ports."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def run_pc_triage(audit: AuditLogger) -> list[DiagnosticCheck]:
    """Run rapid read-only PC / Linux host diagnostics."""
    checks: list[DiagnosticCheck] = []

    uptime_sec = max(0, int(time.time() - psutil.boot_time()))
    uname = platform.uname()
    audit.record(
        AuditEntry(
            ticket_id=audit.ticket_id,
            category=CATEGORY,
            action="psutil_host_inspect",
            note=f"{uname.system} {uname.release} {uname.machine}",
        )
    )
    checks.append(
        DiagnosticCheck(
            name="pc_os_identity",
            category=CATEGORY,
            status=Severity.OK,
            summary=f"{uname.system} {uname.release} ({uname.machine}) | uptime {uptime_sec // 3600}h {(uptime_sec % 3600) // 60}m",
            details={
                "system": uname.system,
                "node": uname.node,
                "release": uname.release,
                "machine": uname.machine,
                "uptime_seconds": uptime_sec,
            },
        )
    )

    # CPU & RAM
    cpu_pct = psutil.cpu_percent(interval=0.2)
    cores = psutil.cpu_count(logical=True) or 1
    vm = psutil.virtual_memory()
    mem_status = Severity.CRITICAL if vm.percent >= 92 else (Severity.WARN if vm.percent >= 80 else Severity.OK)
    cpu_status = Severity.CRITICAL if cpu_pct >= 95 else (Severity.WARN if cpu_pct >= 85 else Severity.OK)
    overall_compute = mem_status if mem_status.value == "critical" else (cpu_status if cpu_status != Severity.OK else mem_status)

    checks.append(
        DiagnosticCheck(
            name="pc_cpu_memory",
            category=CATEGORY,
            status=overall_compute,
            summary=f"CPU {cpu_pct:.1f}% ({cores} logical) | RAM {vm.percent:.1f}% ({vm.available // (1024**2)} MiB free)",
            details={
                "cpu_percent": cpu_pct,
                "logical_cores": cores,
                "ram_total_mb": vm.total // (1024**2),
                "ram_available_mb": vm.available // (1024**2),
                "ram_percent": vm.percent,
            },
            recommendation="High memory/CPU load detected — check runaway processes before running recovery or models."
            if overall_compute != Severity.OK
            else None,
        )
    )

    # Filesystem capacity (fallback to df -kP if /proc/filesystems is restricted, e.g. Android PRoot)
    immutable_prefixes = (
        "/system",
        "/system_ext",
        "/system_dlkm",
        "/vendor",
        "/vendor_dlkm",
        "/product",
        "/odm",
        "/apex",
        "/linkerconfig",
        "/dev",
        "/proc",
        "/sys",
    )
    seen_mounts: set[str] = set()
    mount_summaries: list[str] = []
    worst_disk = Severity.OK
    mount_details: list[dict[str, object]] = []
    partitions: list[tuple[str, str, str, str]] = []
    try:
        for part in psutil.disk_partitions(all=False):
            partitions.append((part.device, part.mountpoint, part.fstype, part.opts))
    except (PermissionError, OSError):
        df_bin = shutil.which("df")
        if df_bin:
            try:
                df_res = run_readonly([df_bin, "-kP"], audit=audit, category=CATEGORY, timeout=5)
                if df_res.exit_code == 0:
                    for line in df_res.stdout.splitlines()[1:]:
                        cols = line.split(None, 5)
                        if len(cols) == 6:
                            partitions.append((cols[0], cols[5], "df", "ro-query"))
            except (subprocess.TimeoutExpired, OSError):
                pass
        if not partitions:
            partitions.append(("workspace", "/home/wolf/LA_Tech", "unknown", "ro-query"))

    for device, mountpoint, fstype, opts in partitions:
        if mountpoint in seen_mounts:
            continue
        seen_mounts.add(mountpoint)
        if any(mountpoint == p or mountpoint.startswith(p + "/") for p in immutable_prefixes):
            continue
        if "ro" in opts.split(","):
            continue
        try:
            usage = psutil.disk_usage(mountpoint)
        except OSError:
            continue
        if usage.total == 0:
            continue
        if usage.percent >= 95:
            worst_disk = Severity.CRITICAL
        elif usage.percent >= 85 and worst_disk == Severity.OK:
            worst_disk = Severity.WARN
        free_gb = round(usage.free / (1024**3), 2)
        mount_summaries.append(f"{mountpoint}: {usage.percent:.0f}% ({free_gb} GiB free)")
        mount_details.append(
            {
                "device": device,
                "mountpoint": mountpoint,
                "fstype": fstype,
                "opts": opts,
                "percent": usage.percent,
                "free_gb": free_gb,
            }
        )

    checks.append(
        DiagnosticCheck(
            name="pc_filesystems",
            category=CATEGORY,
            status=worst_disk,
            summary="; ".join(mount_summaries[:4]) if mount_summaries else "No readable mounted filesystems.",
            details={"mounts": mount_details},
            recommendation="Low disk space detected on mounted volume (>=85% full)." if worst_disk != Severity.OK else None,
        )
    )

    # Block devices via lsblk (read-only)
    lsblk_bin = shutil.which("lsblk")
    if lsblk_bin:
        try:
            res = run_readonly(
                [lsblk_bin, "-J", "-o", "NAME,SIZE,TYPE,FSTYPE,MOUNTPOINT,UUID,MODEL"],
                audit=audit,
                category=CATEGORY,
            )
            if res.io_error_detected:
                checks.append(
                    DiagnosticCheck(
                        name="pc_block_devices",
                        category=CATEGORY,
                        status=Severity.HALT,
                        summary="I/O error encountered enumerating block devices.",
                        details={"stderr": res.stderr.strip()},
                    )
                )
            elif res.exit_code == 0 and res.stdout.strip():
                blk_data = json.loads(res.stdout)
                devs = blk_data.get("blockdevices", [])
                checks.append(
                    DiagnosticCheck(
                        name="pc_block_devices",
                        category=CATEGORY,
                        status=Severity.OK,
                        summary=f"Enumerated {len(devs)} top-level block device(s).",
                        details={"blockdevices": devs},
                    )
                )
            else:
                checks.append(
                    DiagnosticCheck(
                        name="pc_block_devices",
                        category=CATEGORY,
                        status=Severity.WARN,
                        summary=f"lsblk restricted or unavailable in container ({res.stderr.strip() or f'exit {res.exit_code}'}).",
                        details={"stderr": res.stderr.strip(), "exit_code": res.exit_code},
                    )
                )
        except (subprocess.TimeoutExpired, json.JSONDecodeError, OSError) as exc:
            checks.append(
                DiagnosticCheck(
                    name="pc_block_devices",
                    category=CATEGORY,
                    status=Severity.WARN,
                    summary=f"lsblk inspection note: {exc}",
                )
            )

    # Hardware & AI stack readiness
    ai_status = {tool: shutil.which(tool) for tool in AI_TOOLS}
    hw_status = {tool: shutil.which(tool) for tool in HW_TOOLS}
    ollama_listening = _probe_tcp("127.0.0.1", 11434)
    present_ai = [name for name, p in ai_status.items() if p]
    missing_ai = [name for name, p in ai_status.items() if not p]

    checks.append(
        DiagnosticCheck(
            name="pc_ai_and_hw_stack",
            category=CATEGORY,
            status=Severity.OK if present_ai else Severity.WARN,
            summary=f"AI tools present: {', '.join(present_ai) or 'none'} | Ollama :11434={'up' if ollama_listening else 'down'}",
            details={
                "ai_tools": ai_status,
                "hw_tools": hw_status,
                "ollama_port_11434_open": ollama_listening,
                "missing_ai_tools": missing_ai,
            },
            recommendation=f"Optional AI runtimes not in PATH: {', '.join(missing_ai)}." if missing_ai else None,
        )
    )

    return checks

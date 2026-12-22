"""Read-only PC / Linux hardware, storage, thermal, USB, and AI tooling diagnostics."""

from __future__ import annotations

import json
import platform
import shutil
import socket
import time
from concurrent.futures import ThreadPoolExecutor

import psutil

from diagnosis.core.audit import REPO_ROOT, AuditLogger
from diagnosis.core.models import AuditEntry, DiagnosticCheck, Severity
from diagnosis.core.safety import CommandResult, CommandTimeoutError, run_readonly

CATEGORY = "pc"
AI_TOOLS = ("agy", "ollama", "hermes", "opencode")
HW_TOOLS = ("lsblk", "lsusb", "lspci", "smartctl", "dmidecode")
IMMUTABLE_PREFIXES = (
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


def _probe_tcp(host: str, port: int, timeout: float = 0.4) -> bool:
    """Read-only TCP connect probe for local service ports."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _check_os_identity(audit: AuditLogger) -> DiagnosticCheck:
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
    return DiagnosticCheck(
        name="pc_os_identity",
        category=CATEGORY,
        check_type="software",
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


def _check_cpu_memory() -> DiagnosticCheck:
    cpu_pct = psutil.cpu_percent(interval=0.1)
    cores = psutil.cpu_count(logical=True) or 1
    vm = psutil.virtual_memory()
    mem_status = Severity.CRITICAL if vm.percent >= 92 else (Severity.WARN if vm.percent >= 80 else Severity.OK)
    cpu_status = Severity.CRITICAL if cpu_pct >= 95 else (Severity.WARN if cpu_pct >= 85 else Severity.OK)
    overall = mem_status if mem_status == Severity.CRITICAL else (cpu_status if cpu_status != Severity.OK else mem_status)
    return DiagnosticCheck(
        name="pc_cpu_memory",
        category=CATEGORY,
        check_type="hardware",
        status=overall,
        summary=f"CPU {cpu_pct:.1f}% ({cores} logical) | RAM {vm.percent:.1f}% ({vm.available // (1024**2)} MiB free)",
        details={
            "cpu_percent": cpu_pct,
            "logical_cores": cores,
            "ram_total_mb": vm.total // (1024**2),
            "ram_available_mb": vm.available // (1024**2),
            "ram_percent": vm.percent,
        },
        recommendation="High memory/CPU load detected — check runaway processes before running recovery or models."
        if overall != Severity.OK
        else None,
    )


def _check_thermals() -> DiagnosticCheck | None:
    try:
        temps = psutil.sensors_temperatures() if hasattr(psutil, "sensors_temperatures") else {}
    except (OSError, AttributeError):
        return None
    if not temps:
        return None

    readings: dict[str, float] = {}
    for chip, entries in temps.items():
        for ent in entries:
            if ent.current is not None:
                readings[f"{chip}:{ent.label or 'sensor'}"] = round(float(ent.current), 1)
    if not readings:
        return None

    hottest_label, max_temp = max(readings.items(), key=lambda kv: kv[1])
    t_status = Severity.CRITICAL if max_temp >= 90.0 else (Severity.WARN if max_temp >= 80.0 else Severity.OK)
    return DiagnosticCheck(
        name="pc_thermals",
        category=CATEGORY,
        check_type="hardware",
        status=t_status,
        summary=f"Peak temp: {max_temp:.1f}C ({hottest_label}) across {len(readings)} sensor(s)",
        details={"max_temp_c": round(max_temp, 1), "hottest_sensor": hottest_label, "readings": readings},
        recommendation="Elevated hardware temperature — inspect cooling fan, heatsink dust, and thermal paste."
        if t_status != Severity.OK
        else None,
    )


def _collect_partitions(audit: AuditLogger) -> list[tuple[str, str, str, str]]:
    try:
        return [(p.device, p.mountpoint, p.fstype, p.opts) for p in psutil.disk_partitions(all=False)]
    except (PermissionError, OSError):
        pass

    partitions: list[tuple[str, str, str, str]] = []
    df_bin = shutil.which("df")
    if df_bin:
        try:
            df_res = run_readonly([df_bin, "-kP"], audit=audit, category=CATEGORY, timeout=4)
            if df_res.exit_code == 0:
                for line in df_res.stdout.splitlines()[1:]:
                    cols = line.split(None, 5)
                    if len(cols) == 6:
                        partitions.append((cols[0], cols[5], "df", "ro-query"))
        except (CommandTimeoutError, OSError):
            pass
    return partitions or [("workspace", str(REPO_ROOT), "unknown", "ro-query")]


def _is_skipped_mount(mountpoint: str, opts: str) -> bool:
    if "ro" in opts.split(","):
        return True
    return any(mountpoint == p or mountpoint.startswith(p + "/") for p in IMMUTABLE_PREFIXES)


def _check_filesystems(audit: AuditLogger) -> DiagnosticCheck:
    seen_mounts: set[str] = set()
    mount_summaries: list[str] = []
    worst_disk = Severity.OK
    mount_details: list[dict[str, object]] = []

    for device, mountpoint, fstype, opts in _collect_partitions(audit):
        if mountpoint in seen_mounts or _is_skipped_mount(mountpoint, opts):
            continue
        seen_mounts.add(mountpoint)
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

    return DiagnosticCheck(
        name="pc_filesystems",
        category=CATEGORY,
        check_type="software",
        status=worst_disk,
        summary="; ".join(mount_summaries[:4]) if mount_summaries else "No readable mounted filesystems.",
        details={"mounts": mount_details},
        recommendation="Low disk space detected on mounted volume (>=85% full)." if worst_disk != Severity.OK else None,
    )


def _parse_lsblk_result(blk_res: CommandResult | None) -> DiagnosticCheck | None:
    if blk_res is None:
        return None
    if blk_res.io_error_detected:
        return DiagnosticCheck(
            name="pc_block_devices",
            category=CATEGORY,
            check_type="hardware",
            status=Severity.HALT,
            summary="I/O error encountered enumerating block devices.",
            details={"stderr": blk_res.stderr.strip()},
        )
    if blk_res.exit_code == 0 and blk_res.stdout.strip():
        devs = json.loads(blk_res.stdout).get("blockdevices", [])
        return DiagnosticCheck(
            name="pc_block_devices",
            category=CATEGORY,
            check_type="hardware",
            status=Severity.OK,
            summary=f"Enumerated {len(devs)} top-level block device(s).",
            details={"blockdevices": devs},
        )
    return DiagnosticCheck(
        name="pc_block_devices",
        category=CATEGORY,
        check_type="hardware",
        status=Severity.WARN,
        summary=f"lsblk restricted or unavailable ({blk_res.stderr.strip() or f'exit {blk_res.exit_code}'}).",
        details={"stderr": blk_res.stderr.strip(), "exit_code": blk_res.exit_code},
    )


def _check_ai_and_hw_stack(ollama_listening: bool) -> DiagnosticCheck:
    ai_status = {tool: shutil.which(tool) for tool in AI_TOOLS}
    hw_status = {tool: shutil.which(tool) for tool in HW_TOOLS}
    present_ai = [name for name, p in ai_status.items() if p]
    missing_ai = [name for name, p in ai_status.items() if not p]
    return DiagnosticCheck(
        name="pc_ai_and_hw_stack",
        category=CATEGORY,
        check_type="software",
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


def _check_pc_smart(blk_chk: DiagnosticCheck | None, audit: AuditLogger) -> DiagnosticCheck | None:
    smart_bin = shutil.which("smartctl")
    if not smart_bin or blk_chk is None or blk_chk.status != Severity.OK:
        return None
    devs = (blk_chk.details or {}).get("blockdevices") or []
    results: list[dict[str, str]] = []
    worst = Severity.OK
    for dev in devs[:4]:
        if dev.get("type") != "disk":
            continue
        path = f"/dev/{dev.get('name')}"
        try:
            res = run_readonly([smart_bin, "-H", path], audit=audit, category=CATEGORY, target_path=path, timeout=4)
        except (CommandTimeoutError, OSError):
            continue
        out = f"{res.stdout}\n{res.stderr}".strip()
        if "FAILED" in out.upper():
            worst = Severity.CRITICAL
            state = "FAILED"
        elif "PASSED" in out.upper() or "OK" in out.upper():
            state = "PASSED"
        else:
            state = f"restricted (exit {res.exit_code})"
        results.append({"path": path, "smart_health": state})
    if not results:
        return None
    return DiagnosticCheck(
        name="pc_drive_smart",
        category=CATEGORY,
        check_type="hardware",
        status=worst,
        summary="; ".join(f"{r['path']}: {r['smart_health']}" for r in results),
        details={"drives": results},
        recommendation="Drive SMART health FAILED — stop and route to data_recovery imaging immediately."
        if worst == Severity.CRITICAL
        else None,
    )


def run_pc_triage(audit: AuditLogger) -> list[DiagnosticCheck]:
    """Run rapid read-only PC / Linux host diagnostics."""
    checks: list[DiagnosticCheck] = [_check_os_identity(audit)]
    lsblk_bin = shutil.which("lsblk")
    lsusb_bin = shutil.which("lsusb")

    def _run_lsblk() -> CommandResult | None:
        if not lsblk_bin:
            return None
        return run_readonly(
            [lsblk_bin, "-J", "-o", "NAME,SIZE,TYPE,FSTYPE,MOUNTPOINT,UUID,MODEL"],
            audit=audit,
            category=CATEGORY,
            timeout=4,
        )

    def _run_lsusb() -> CommandResult | None:
        if not lsusb_bin:
            return None
        return run_readonly([lsusb_bin], audit=audit, category=CATEGORY, timeout=4)

    with ThreadPoolExecutor(max_workers=3) as pool:
        f_blk = pool.submit(_run_lsblk)
        f_usb = pool.submit(_run_lsusb)
        f_ollama = pool.submit(_probe_tcp, "127.0.0.1", 11434)

        checks.append(_check_cpu_memory())
        thermal_chk = _check_thermals()
        if thermal_chk is not None:
            checks.append(thermal_chk)
        checks.append(_check_filesystems(audit))

        blk_chk: DiagnosticCheck | None = None
        try:
            blk_chk = _parse_lsblk_result(f_blk.result())
            if blk_chk is not None:
                checks.append(blk_chk)
        except (CommandTimeoutError, json.JSONDecodeError, OSError) as exc:
            checks.append(
                DiagnosticCheck(
                    name="pc_block_devices",
                    category=CATEGORY,
                    check_type="hardware",
                    status=Severity.WARN,
                    summary=f"lsblk inspection note: {exc}",
                )
            )
        smart_chk = _check_pc_smart(blk_chk, audit)
        if smart_chk is not None:
            checks.append(smart_chk)

        try:
            usb_res = f_usb.result()
            if usb_res is not None and usb_res.exit_code == 0:
                usb_lines = [ln.strip() for ln in usb_res.stdout.splitlines() if ln.strip()]
                checks.append(
                    DiagnosticCheck(
                        name="pc_usb_devices",
                        category=CATEGORY,
                        check_type="hardware",
                        status=Severity.OK,
                        summary=f"Detected {len(usb_lines)} USB bus device(s).",
                        details={"usb_devices": usb_lines[:20]},
                    )
                )
        except (CommandTimeoutError, OSError):
            pass

        ollama_listening = f_ollama.result()

    checks.append(_check_ai_and_hw_stack(ollama_listening))
    return checks

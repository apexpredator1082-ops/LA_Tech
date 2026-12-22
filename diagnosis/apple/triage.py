"""Read-only Apple / iOS intake diagnostics via libimobiledevice."""

from __future__ import annotations

import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor

from diagnosis.core.audit import AuditLogger
from diagnosis.core.models import DiagnosticCheck, Severity
from diagnosis.core.safety import run_readonly

CATEGORY = "apple"


def _parse_kv_lines(output: str) -> dict[str, str]:
    """Parse `Key: Value` output from ideviceinfo into a dictionary."""
    parsed: dict[str, str] = {}
    for line in output.splitlines():
        if ":" in line:
            key, val = line.split(":", 1)
            parsed[key.strip()] = val.strip()
    return parsed


def _run_tool(cmd: list[str], audit: AuditLogger, target_path: str | None = None, timeout: int = 5) -> tuple[bool, str, str, bool]:
    """Execute a read-only Apple CLI tool safely, handling missing tools/timeouts."""
    try:
        res = run_readonly(cmd, audit=audit, category=CATEGORY, target_path=target_path, timeout=timeout)
        return (res.exit_code == 0, res.stdout, res.stderr, res.io_error_detected)
    except FileNotFoundError:
        return (False, "", f"Missing tool: {cmd[0]}", False)
    except subprocess.TimeoutExpired:
        return (False, "", f"Timed out running {' '.join(cmd)}", False)


def run_apple_triage(audit: AuditLogger) -> list[DiagnosticCheck]:
    """Run rapid read-only iOS/Apple device checks (parallel per connected UDID)."""
    checks: list[DiagnosticCheck] = []
    idevice_id_bin = shutil.which("idevice_id")
    ideviceinfo_bin = shutil.which("ideviceinfo")
    optional_tools = {
        "idevicecrashreport": shutil.which("idevicecrashreport"),
        "idevicediagnostics": shutil.which("idevicediagnostics"),
    }

    if not idevice_id_bin or not ideviceinfo_bin:
        missing = [name for name, path in (("idevice_id", idevice_id_bin), ("ideviceinfo", ideviceinfo_bin)) if not path]
        checks.append(
            DiagnosticCheck(
                name="apple_tooling",
                category=CATEGORY,
                check_type="software",
                status=Severity.WARN,
                summary=f"Missing libimobiledevice tools: {', '.join(missing)}",
                details={"missing": missing, "optional_tools": optional_tools},
                recommendation="Install libimobiledevice (`sudo apt install libimobiledevice-utils usbmuxd`).",
            )
        )
        return checks

    ok, stdout, stderr, io_err = _run_tool([idevice_id_bin, "-l"], audit)
    if io_err:
        checks.append(
            DiagnosticCheck(
                name="apple_usb_bus",
                category=CATEGORY,
                check_type="hardware",
                status=Severity.HALT,
                summary="USB/I/O error communicating with Apple device.",
                details={"stderr": stderr.strip()},
                recommendation="HALT per AGENT.md: inspect cable/port before retrying.",
            )
        )
        return checks

    udids = [line.strip() for line in stdout.splitlines() if line.strip()]
    if not ok or not udids:
        checks.append(
            DiagnosticCheck(
                name="apple_device_detection",
                category=CATEGORY,
                check_type="hardware",
                status=Severity.WARN if ok else Severity.CRITICAL,
                summary="No iOS device detected via USB." if ok else f"idevice_id failed: {stderr.strip() or 'unknown error'}",
                details={"udids": udids, "stderr": stderr.strip(), "optional_tools": optional_tools},
                recommendation="Connect device via USB, unlock screen, and tap 'Trust This Computer' (or check usbmuxd).",
            )
        )
        return checks

    checks.append(
        DiagnosticCheck(
            name="apple_device_detection",
            category=CATEGORY,
            check_type="hardware",
            status=Severity.OK,
            summary=f"Detected {len(udids)} iOS device(s).",
            details={"udids": udids, "optional_tools": optional_tools},
        )
    )

    for udid in udids:
        # Run general info, battery, and disk_usage concurrently for fastest bench turnaround.
        with ThreadPoolExecutor(max_workers=3) as pool:
            f_info = pool.submit(_run_tool, [ideviceinfo_bin, "-u", udid], audit, udid)
            f_bat = pool.submit(_run_tool, [ideviceinfo_bin, "-u", udid, "-q", "com.apple.mobile.battery"], audit, udid)
            f_disk = pool.submit(_run_tool, [ideviceinfo_bin, "-u", udid, "-q", "com.apple.disk_usage"], audit, udid)
            info_ok, info_out, info_err, info_io = f_info.result()
            bat_ok, bat_out, _, _ = f_bat.result()
            disk_ok, disk_out, _, _ = f_disk.result()

        if info_io:
            checks.append(
                DiagnosticCheck(
                    name=f"apple_info_{udid[:8]}",
                    category=CATEGORY,
                    check_type="hardware",
                    status=Severity.HALT,
                    summary="I/O error reading Apple device properties.",
                    details={"udid": udid, "stderr": info_err.strip()},
                )
            )
            continue
        if not info_ok:
            msg = info_err.strip() or info_out.strip() or "Unable to pair/query device"
            checks.append(
                DiagnosticCheck(
                    name=f"apple_pairing_{udid[:8]}",
                    category=CATEGORY,
                    check_type="software",
                    status=Severity.WARN,
                    summary=f"Device {udid[:8]}... not trusted/paired: {msg}",
                    details={"udid": udid, "error": msg},
                    recommendation="Unlock device and accept Trust prompt, or verify usbmuxd permissions.",
                )
            )
            continue

        props = _parse_kv_lines(info_out)
        summary_parts = [
            props.get("DeviceName", "Apple Device"),
            props.get("ProductType", "unknown-model"),
            f"iOS {props.get('ProductVersion', '?')}",
        ]
        checks.append(
            DiagnosticCheck(
                name=f"apple_identity_{udid[:8]}",
                category=CATEGORY,
                check_type="software",
                status=Severity.OK,
                summary=" | ".join(summary_parts),
                details={
                    "udid": udid,
                    "product_type": props.get("ProductType"),
                    "ios_version": props.get("ProductVersion"),
                    "build_version": props.get("BuildVersion"),
                    "activation_state": props.get("ActivationState"),
                    "passcode_locked": props.get("PasswordProtected"),
                },
            )
        )

        # Battery domain check
        if bat_ok and bat_out.strip():
            bat = _parse_kv_lines(bat_out)
            cap_raw = bat.get("BatteryCurrentCapacity")
            cap = int(cap_raw) if cap_raw and cap_raw.isdigit() else None
            bat_status = Severity.WARN if (cap is not None and cap <= 15) else Severity.OK
            checks.append(
                DiagnosticCheck(
                    name=f"apple_battery_{udid[:8]}",
                    category=CATEGORY,
                    check_type="hardware",
                    status=bat_status,
                    summary=f"Battery charge: {cap if cap is not None else '?'}% (charging={bat.get('BatteryIsCharging', '?')})",
                    details=bat,
                    recommendation="Charge device before long diagnostics if <= 15%." if bat_status == Severity.WARN else None,
                )
            )

        # Disk usage domain check (>=90% WARN, >=95% CRITICAL per apple/AGENT.md)
        if disk_ok and disk_out.strip():
            disk = _parse_kv_lines(disk_out)
            total_b = int(disk["TotalDataCapacity"]) if disk.get("TotalDataCapacity", "").isdigit() else 0
            avail_b = int(disk["TotalDataAvailable"]) if disk.get("TotalDataAvailable", "").isdigit() else 0
            used_pct = round(((total_b - avail_b) / total_b) * 100, 1) if total_b > 0 else None
            disk_status = Severity.OK
            rec = None
            if used_pct is not None and used_pct >= 95:
                disk_status = Severity.CRITICAL
                rec = "Storage critically full (>=95%): common cause of iOS boot-loops and crash instability."
            elif used_pct is not None and used_pct >= 90:
                disk_status = Severity.WARN
                rec = "Storage high (>=90%): back up before any iOS update."
            checks.append(
                DiagnosticCheck(
                    name=f"apple_storage_{udid[:8]}",
                    category=CATEGORY,
                    check_type="software",
                    status=disk_status,
                    summary=f"Data partition used: {used_pct}%" if used_pct is not None else "Storage telemetry read.",
                    details={"used_pct": used_pct, "total_bytes": total_b, "available_bytes": avail_b},
                    recommendation=rec,
                )
            )

    return checks

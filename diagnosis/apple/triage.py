"""Read-only Apple / iOS intake diagnostics via libimobiledevice."""

from __future__ import annotations

import shutil
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from diagnosis.core.audit import AuditLogger
from diagnosis.core.models import DiagnosticCheck, Severity
from diagnosis.core.safety import CommandTimeoutError, run_readonly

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
    except CommandTimeoutError:
        return (False, "", f"Timed out running {' '.join(cmd)}", False)


def _check_ios_panic_logs(crash_bin: str | None, udid: str, audit: AuditLogger) -> DiagnosticCheck | None:
    """Read-only check for iOS kernel panic logs (`panic-full*.ips`) using `-k` (keep on device)."""
    if not crash_bin:
        return None
    with tempfile.TemporaryDirectory(prefix="latech_ios_crash_") as tmpdir:
        ok, _, _, _ = _run_tool([crash_bin, "-k", "-u", udid, tmpdir], audit, udid, timeout=8)
        if not ok:
            return None
        panics = sorted(p.name for p in Path(tmpdir).rglob("panic-full*"))
    return DiagnosticCheck(
        name=f"apple_panic_logs_{udid[:8]}",
        category=CATEGORY,
        check_type="hardware",
        status=Severity.WARN if panics else Severity.OK,
        summary=f"Found {len(panics)} kernel panic log(s) (`panic-full*`)." if panics else "No iOS kernel panic logs (`panic-full*`) found.",
        details={"panic_logs": panics[:10]},
        recommendation="Inspect latest panic-full string (e.g. thermalmonitord, mic1, NAND) to pinpoint failing hardware sensor/IC."
        if panics
        else None,
    )


def _build_ios_battery_check(udid: str, bat_out: str) -> DiagnosticCheck:
    bat = _parse_kv_lines(bat_out)
    cap_raw = bat.get("BatteryCurrentCapacity")
    cap = int(cap_raw) if cap_raw and cap_raw.isdigit() else None
    bat_status = Severity.WARN if (cap is not None and cap <= 15) else Severity.OK
    return DiagnosticCheck(
        name=f"apple_battery_{udid[:8]}",
        category=CATEGORY,
        check_type="hardware",
        status=bat_status,
        summary=f"Battery charge: {cap if cap is not None else '?'}% (charging={bat.get('BatteryIsCharging', '?')})",
        details=bat,
        recommendation="Charge device before long diagnostics if <= 15%." if bat_status == Severity.WARN else None,
    )


def _build_ios_storage_check(udid: str, disk_out: str) -> DiagnosticCheck:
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
    return DiagnosticCheck(
        name=f"apple_storage_{udid[:8]}",
        category=CATEGORY,
        check_type="software",
        status=disk_status,
        summary=f"Data partition used: {used_pct}%" if used_pct is not None else "Storage telemetry read.",
        details={"used_pct": used_pct, "total_bytes": total_b, "available_bytes": avail_b},
        recommendation=rec,
    )


def _inspect_ios_device(
    ideviceinfo_bin: str,
    udid: str,
    crash_bin: str | None,
    audit: AuditLogger,
) -> list[DiagnosticCheck]:
    with ThreadPoolExecutor(max_workers=3) as pool:
        f_info = pool.submit(_run_tool, [ideviceinfo_bin, "-u", udid], audit, udid)
        f_bat = pool.submit(_run_tool, [ideviceinfo_bin, "-u", udid, "-q", "com.apple.mobile.battery"], audit, udid)
        f_disk = pool.submit(_run_tool, [ideviceinfo_bin, "-u", udid, "-q", "com.apple.disk_usage"], audit, udid)
        info_ok, info_out, info_err, info_io = f_info.result()
        bat_ok, bat_out, _, _ = f_bat.result()
        disk_ok, disk_out, _, _ = f_disk.result()

    if info_io:
        return [
            DiagnosticCheck(
                name=f"apple_info_{udid[:8]}",
                category=CATEGORY,
                check_type="hardware",
                status=Severity.HALT,
                summary="I/O error reading Apple device properties.",
                details={"udid": udid, "stderr": info_err.strip()},
            )
        ]
    if not info_ok:
        msg = info_err.strip() or info_out.strip() or "Unable to pair/query device"
        return [
            DiagnosticCheck(
                name=f"apple_pairing_{udid[:8]}",
                category=CATEGORY,
                check_type="software",
                status=Severity.WARN,
                summary=f"Device {udid[:8]}... not trusted/paired: {msg}",
                details={"udid": udid, "error": msg},
                recommendation="Unlock device and accept Trust prompt, or verify usbmuxd permissions.",
            )
        ]

    props = _parse_kv_lines(info_out)
    summary_parts = [
        props.get("DeviceName", "Apple Device"),
        props.get("ProductType", "unknown-model"),
        f"iOS {props.get('ProductVersion', '?')}",
    ]
    checks: list[DiagnosticCheck] = [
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
    ]
    if bat_ok and bat_out.strip():
        checks.append(_build_ios_battery_check(udid, bat_out))
    if disk_ok and disk_out.strip():
        checks.append(_build_ios_storage_check(udid, disk_out))
    panic_chk = _check_ios_panic_logs(crash_bin, udid, audit)
    if panic_chk is not None:
        checks.append(panic_chk)
    return checks


def _check_xcode_devicectl(audit: AuditLogger) -> DiagnosticCheck | None:
    """On macOS with Xcode 15+, run read-only `xcrun devicectl list devices` for iOS 17/18+ CoreDevice."""
    xcrun_bin = shutil.which("xcrun")
    if not xcrun_bin:
        return None
    ok, out, _, _ = _run_tool([xcrun_bin, "devicectl", "list", "devices"], audit, timeout=6)
    if not ok or not out.strip():
        return None
    lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
    return DiagnosticCheck(
        name="apple_xcode_devicectl",
        category=CATEGORY,
        check_type="software",
        status=Severity.OK,
        summary=f"Xcode CoreDevice (`xcrun devicectl`) active ({max(0, len(lines) - 2)} line(s) reported).",
        details={"output": lines[:20]},
    )


def run_apple_triage(audit: AuditLogger) -> list[DiagnosticCheck]:
    """Run rapid read-only iOS/Apple device checks (parallel per connected UDID)."""
    idevice_id_bin = shutil.which("idevice_id")
    ideviceinfo_bin = shutil.which("ideviceinfo")
    optional_tools = {
        "idevicecrashreport": shutil.which("idevicecrashreport"),
        "idevicediagnostics": shutil.which("idevicediagnostics"),
        "xcrun": shutil.which("xcrun"),
        "cfgutil": shutil.which("cfgutil"),
    }

    if not idevice_id_bin or not ideviceinfo_bin:
        missing = [name for name, path in (("idevice_id", idevice_id_bin), ("ideviceinfo", ideviceinfo_bin)) if not path]
        return [
            DiagnosticCheck(
                name="apple_tooling",
                category=CATEGORY,
                check_type="software",
                status=Severity.WARN,
                summary=f"Missing libimobiledevice tools: {', '.join(missing)}",
                details={"missing": missing, "optional_tools": optional_tools},
                recommendation="Install libimobiledevice (`sudo apt install libimobiledevice-utils usbmuxd`).",
            )
        ]

    ok, stdout, stderr, io_err = _run_tool([idevice_id_bin, "-l"], audit)
    if io_err:
        return [
            DiagnosticCheck(
                name="apple_usb_bus",
                category=CATEGORY,
                check_type="hardware",
                status=Severity.HALT,
                summary="USB/I/O error communicating with Apple device.",
                details={"stderr": stderr.strip()},
                recommendation="HALT per AGENT.md: inspect cable/port before retrying.",
            )
        ]

    udids = [line.strip() for line in stdout.splitlines() if line.strip()]
    if not ok or not udids:
        return [
            DiagnosticCheck(
                name="apple_device_detection",
                category=CATEGORY,
                check_type="hardware",
                status=Severity.WARN if ok else Severity.CRITICAL,
                summary="No iOS device detected via USB." if ok else f"idevice_id failed: {stderr.strip() or 'unknown error'}",
                details={"udids": udids, "stderr": stderr.strip(), "optional_tools": optional_tools},
                recommendation="Connect device via USB, unlock screen, and tap 'Trust This Computer' (or check usbmuxd).",
            )
        ]

    checks: list[DiagnosticCheck] = [
        DiagnosticCheck(
            name="apple_device_detection",
            category=CATEGORY,
            check_type="hardware",
            status=Severity.OK,
            summary=f"Detected {len(udids)} iOS device(s).",
            details={"udids": udids, "optional_tools": optional_tools},
        )
    ]
    for udid in udids:
        checks.extend(_inspect_ios_device(ideviceinfo_bin, udid, optional_tools.get("idevicecrashreport"), audit))
    xcode_chk = _check_xcode_devicectl(audit)
    if xcode_chk is not None:
        checks.append(xcode_chk)
    return checks

"""Read-only macOS intake diagnostics (native Mac host or Linux bench USB/APFS inspection)."""

from __future__ import annotations

import json
import platform
import re
import shutil
from concurrent.futures import ThreadPoolExecutor

import psutil

from diagnosis.core.audit import AuditLogger
from diagnosis.core.models import DiagnosticCheck, Severity
from diagnosis.core.safety import CommandTimeoutError, run_readonly

CATEGORY = "macos"
_APPLE_USB_RE = re.compile(r"ID\s+05ac:([0-9a-fA-F]{4})\s*(.*)", re.IGNORECASE)
_APPLE_MODES: dict[str, str] = {
    "1227": "Apple DFU Mode (Recovery/Restore)",
    "1281": "Apple Recovery Mode (iBoot)",
    "1800": "Apple Target Disk Mode / USB Bridge",
    "1905": "Apple Silicon / T2 BridgeOS USB",
}


def _run_tool(cmd: list[str], audit: AuditLogger, timeout: int = 5) -> tuple[bool, str, str, bool]:
    try:
        res = run_readonly(cmd, audit=audit, category=CATEGORY, timeout=timeout)
        return (res.exit_code == 0, res.stdout, res.stderr, res.io_error_detected)
    except FileNotFoundError:
        return (False, "", f"Missing tool: {cmd[0]}", False)
    except CommandTimeoutError:
        return (False, "", f"Timed out running {' '.join(cmd)}", False)


def _run_optional(binary: str, args: list[str], audit: AuditLogger, timeout: int = 5) -> tuple[bool, str, str, bool]:
    bin_p = shutil.which(binary)
    return _run_tool([bin_p, *args], audit, timeout=timeout) if bin_p else (False, "", f"{binary} missing", False)


def _parse_kv_lines(text: str) -> dict[str, str]:
    parsed: dict[str, str] = {}
    for line in text.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            parsed[k.strip()] = v.strip()
    return parsed


def _build_native_identity(sw_ok: bool, sw_out: str, hw_ok: bool, hw_out: str) -> DiagnosticCheck:
    sw_map = _parse_kv_lines(sw_out)
    hw_map = {k.lower(): v for k, v in _parse_kv_lines(hw_out).items()}
    model_id = hw_map.get("model identifier", "")
    model_name = hw_map.get("model name", "")
    chip = hw_map.get("chip") or hw_map.get("processor name", "")
    return DiagnosticCheck(
        name="macos_identity",
        category=CATEGORY,
        check_type="software",
        status=Severity.OK if (sw_ok or hw_ok) else Severity.WARN,
        summary=f"{model_name or 'Mac'} ({model_id or 'unknown'}) | macOS {sw_map.get('ProductVersion', '?')} ({sw_map.get('BuildVersion', '?')})",
        details={
            "model_name": model_name,
            "model_identifier": model_id,
            "chip": chip,
            "macos_version": sw_map.get("ProductVersion"),
            "build_version": sw_map.get("BuildVersion"),
        },
    )


def _check_macos_root_storage() -> DiagnosticCheck | None:
    try:
        usage = psutil.disk_usage("/")
    except OSError:
        return None
    disk_sev = Severity.CRITICAL if usage.percent >= 95 else (Severity.WARN if usage.percent >= 85 else Severity.OK)
    return DiagnosticCheck(
        name="macos_storage",
        category=CATEGORY,
        check_type="hardware",
        status=disk_sev,
        summary=f"Root volume used: {usage.percent:.1f}% ({usage.free / (1024**3):.1f} GiB free)",
        details={"used_pct": usage.percent, "free_gb": round(usage.free / (1024**3), 2)},
        recommendation="macOS boot volume nearly full — free space or clone before OS updates."
        if disk_sev != Severity.OK
        else None,
    )


def _run_native_macos(audit: AuditLogger) -> list[DiagnosticCheck]:
    """Collect read-only hardware and software telemetry when running directly on macOS."""
    with ThreadPoolExecutor(max_workers=4) as pool:
        f_sw = pool.submit(_run_optional, "sw_vers", [], audit)
        f_hw = pool.submit(_run_optional, "system_profiler", ["SPHardwareDataType"], audit, 6)
        f_batt = pool.submit(_run_optional, "pmset", ["-g", "batt"], audit)
        f_sip = pool.submit(_run_optional, "csrutil", ["status"], audit)
        sw_ok, sw_out, _, _ = f_sw.result()
        hw_ok, hw_out, _, _ = f_hw.result()
        batt_ok, batt_out, _, _ = f_batt.result()
        sip_ok, sip_out, _, _ = f_sip.result()

    checks: list[DiagnosticCheck] = [_build_native_identity(sw_ok, sw_out, hw_ok, hw_out)]

    if batt_ok and batt_out.strip():
        pct_match = re.search(r"(\d+)%", batt_out)
        pct = int(pct_match.group(1)) if pct_match else None
        batt_status = Severity.WARN if (pct is not None and pct <= 15) else Severity.OK
        checks.append(
            DiagnosticCheck(
                name="macos_battery",
                category=CATEGORY,
                check_type="hardware",
                status=batt_status,
                summary=f"Mac battery: {pct}%" if pct is not None else batt_out.splitlines()[-1].strip(),
                details={"percent": pct, "raw": batt_out.strip()},
                recommendation="Connect MagSafe/USB-C charger before long diagnostics."
                if batt_status == Severity.WARN
                else None,
            )
        )

    if sip_ok and sip_out.strip():
        sip_enabled = "enabled" in sip_out.lower()
        checks.append(
            DiagnosticCheck(
                name="macos_sip_status",
                category=CATEGORY,
                check_type="software",
                status=Severity.OK if sip_enabled else Severity.WARN,
                summary=sip_out.strip(),
                details={"sip_enabled": sip_enabled},
                recommendation="System Integrity Protection (SIP) is disabled — confirm if intentional."
                if not sip_enabled
                else None,
            )
        )

    storage_chk = _check_macos_root_storage()
    if storage_chk is not None:
        checks.append(storage_chk)

    apple_bench_tools = {
        "xcodebuild": shutil.which("xcodebuild"),
        "xcrun": shutil.which("xcrun"),
        "cfgutil": shutil.which("cfgutil"),
        "idevice_id": shutil.which("idevice_id"),
    }
    present_tools = [k for k, v in apple_bench_tools.items() if v]
    checks.append(
        DiagnosticCheck(
            name="macos_apple_bench_tools",
            category=CATEGORY,
            check_type="software",
            status=Severity.OK if "xcrun" in present_tools else Severity.WARN,
            summary=f"Apple bench tools ready: {', '.join(present_tools) or 'none'}",
            details={"tools": apple_bench_tools},
            recommendation="Install Xcode + Apple Configurator 2 (`cfgutil`) for Apple Silicon DFU Revive and iOS 17/18+ CoreDevice triage."
            if "xcrun" not in present_tools
            else None,
        )
    )
    return checks


def _parse_apple_usb(usb_ok: bool, usb_out: str) -> list[dict[str, str]]:
    if not usb_ok:
        return []
    apple_usb: list[dict[str, str]] = []
    for line in usb_out.splitlines():
        m = _APPLE_USB_RE.search(line)
        if m:
            pid = m.group(1).lower()
            apple_usb.append(
                {"product_id": pid, "mode": _APPLE_MODES.get(pid, "Apple USB Device"), "description": m.group(2).strip()}
            )
    return apple_usb


def _collect_apfs_volumes(nodes: list[dict[str, object]]) -> list[dict[str, object]]:
    vols: list[dict[str, object]] = []
    for node in nodes:
        fstype = str(node.get("fstype") or "").lower()
        if fstype in {"apfs", "hfsplus", "hfs"}:
            vols.append(
                {
                    "path": node.get("path") or f"/dev/{node.get('name')}",
                    "fstype": fstype,
                    "size": node.get("size"),
                    "model": node.get("model"),
                    "mountpoint": node.get("mountpoint"),
                }
            )
        children = node.get("children")
        if isinstance(children, list):
            vols.extend(_collect_apfs_volumes(children))
    return vols


def _parse_apfs_output(blk_ok: bool, blk_out: str) -> list[dict[str, object]]:
    if not (blk_ok and blk_out.strip()):
        return []
    try:
        return _collect_apfs_volumes(json.loads(blk_out).get("blockdevices", []))
    except json.JSONDecodeError:
        return []


def _run_linux_bench_macos(audit: AuditLogger) -> list[DiagnosticCheck]:
    """Detect attached Macs (DFU/Recovery/Target Disk Mode) and APFS/HFS+ drives from a Linux bench."""
    lsusb_bin = shutil.which("lsusb")
    with ThreadPoolExecutor(max_workers=2) as pool:
        f_usb = pool.submit(_run_optional, "lsusb", [], audit)
        f_blk = pool.submit(_run_optional, "lsblk", ["-J", "-o", "NAME,PATH,SIZE,TYPE,FSTYPE,MOUNTPOINT,MODEL,SERIAL"], audit)
        usb_ok, usb_out, usb_err, usb_io = f_usb.result()
        blk_ok, blk_out, blk_err, blk_io = f_blk.result()

    if usb_io or blk_io:
        return [
            DiagnosticCheck(
                name="macos_bench_io",
                category=CATEGORY,
                check_type="safety",
                status=Severity.HALT,
                summary="Hardware I/O error scanning USB/block buses for attached Mac media.",
                details={"usb_stderr": usb_err.strip(), "blk_stderr": blk_err.strip()},
                recommendation="HALT per AGENT.md: inspect USB-C/Thunderbolt cable and enclosure.",
            )
        ]

    apple_usb = _parse_apple_usb(usb_ok, usb_out)
    if apple_usb:
        dfu_or_rec = any(item["product_id"] in {"1227", "1281"} for item in apple_usb)
        usb_chk = DiagnosticCheck(
            name="macos_usb_detection",
            category=CATEGORY,
            check_type="hardware",
            status=Severity.WARN if dfu_or_rec else Severity.OK,
            summary=f"Detected {len(apple_usb)} Apple USB endpoint(s): {', '.join(i['mode'] for i in apple_usb[:3])}",
            details={"apple_usb_devices": apple_usb},
            recommendation="Mac/Apple device in DFU or Recovery mode — verify customer data backup before restore."
            if dfu_or_rec
            else None,
        )
    else:
        usb_chk = DiagnosticCheck(
            name="macos_usb_detection",
            category=CATEGORY,
            check_type="hardware",
            status=Severity.WARN if lsusb_bin else Severity.UNKNOWN,
            summary="No Mac/Apple USB device detected on Linux bench."
            if lsusb_bin
            else "`lsusb` not installed — install `usbutils` to detect Mac USB/DFU/Target Disk connections.",
            recommendation="Connect Mac via Target Disk Mode / USB-C DFU port, or run `la-diag` directly on macOS.",
        )

    apfs_vols = _parse_apfs_output(blk_ok, blk_out)
    apfs_chk = (
        DiagnosticCheck(
            name="macos_apfs_volumes",
            category=CATEGORY,
            check_type="software",
            status=Severity.OK,
            summary=f"Detected {len(apfs_vols)} macOS APFS/HFS+ volume(s) (read-only metadata).",
            details={"volumes": apfs_vols},
            recommendation="Keep APFS/HFS+ volumes unmounted or read-only (`-o ro`); image before recovery.",
        )
        if apfs_vols
        else DiagnosticCheck(
            name="macos_apfs_volumes",
            category=CATEGORY,
            check_type="software",
            status=Severity.OK,
            summary="No external APFS/HFS+ partitions attached to bench.",
            details={"volumes": []},
        )
    )
    return [usb_chk, apfs_chk]


def run_macos_triage(audit: AuditLogger) -> list[DiagnosticCheck]:
    """Run rapid read-only macOS diagnostics (auto-adapts to native macOS vs Linux bench)."""
    if platform.system() == "Darwin":
        return _run_native_macos(audit)
    return _run_linux_bench_macos(audit)

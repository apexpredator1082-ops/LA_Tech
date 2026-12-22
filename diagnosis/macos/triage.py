"""Read-only macOS intake diagnostics (native Mac host or Linux bench USB/APFS inspection)."""

from __future__ import annotations

import json
import platform
import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor

import psutil

from diagnosis.core.audit import AuditLogger
from diagnosis.core.models import DiagnosticCheck, Severity
from diagnosis.core.safety import run_readonly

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
    except subprocess.TimeoutExpired:
        return (False, "", f"Timed out running {' '.join(cmd)}", False)


def _run_native_macos(audit: AuditLogger) -> list[DiagnosticCheck]:
    """Collect read-only hardware and software telemetry when running directly on macOS."""
    checks: list[DiagnosticCheck] = []

    def _sw_vers() -> tuple[bool, str, str, bool]:
        bin_p = shutil.which("sw_vers")
        return _run_tool([bin_p], audit) if bin_p else (False, "", "sw_vers missing", False)

    def _hw_profile() -> tuple[bool, str, str, bool]:
        bin_p = shutil.which("system_profiler")
        return _run_tool([bin_p, "SPHardwareDataType"], audit, timeout=6) if bin_p else (False, "", "system_profiler missing", False)

    def _battery() -> tuple[bool, str, str, bool]:
        bin_p = shutil.which("pmset")
        return _run_tool([bin_p, "-g", "batt"], audit) if bin_p else (False, "", "pmset missing", False)

    def _sip() -> tuple[bool, str, str, bool]:
        bin_p = shutil.which("csrutil")
        return _run_tool([bin_p, "status"], audit) if bin_p else (False, "", "csrutil missing", False)

    with ThreadPoolExecutor(max_workers=4) as pool:
        f_sw = pool.submit(_sw_vers)
        f_hw = pool.submit(_hw_profile)
        f_batt = pool.submit(_battery)
        f_sip = pool.submit(_sip)
        sw_ok, sw_out, _, _ = f_sw.result()
        hw_ok, hw_out, _, _ = f_hw.result()
        batt_ok, batt_out, _, _ = f_batt.result()
        sip_ok, sip_out, _, _ = f_sip.result()

    # Parse software identity
    sw_map: dict[str, str] = {}
    for line in sw_out.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            sw_map[k.strip()] = v.strip()

    model_id = ""
    model_name = ""
    chip = ""
    for line in hw_out.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            kl = k.strip().lower()
            if kl == "model identifier":
                model_id = v.strip()
            elif kl == "model name":
                model_name = v.strip()
            elif kl in {"chip", "processor name"}:
                chip = v.strip()

    checks.append(
        DiagnosticCheck(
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
    )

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
                recommendation="Connect MagSafe/USB-C charger before long diagnostics." if batt_status == Severity.WARN else None,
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
                recommendation="System Integrity Protection (SIP) is disabled — confirm if intentional." if not sip_enabled else None,
            )
        )

    try:
        usage = psutil.disk_usage("/")
        disk_sev = Severity.CRITICAL if usage.percent >= 95 else (Severity.WARN if usage.percent >= 85 else Severity.OK)
        checks.append(
            DiagnosticCheck(
                name="macos_storage",
                category=CATEGORY,
                check_type="hardware",
                status=disk_sev,
                summary=f"Root volume used: {usage.percent:.1f}% ({usage.free / (1024**3):.1f} GiB free)",
                details={"used_pct": usage.percent, "free_gb": round(usage.free / (1024**3), 2)},
                recommendation="macOS boot volume nearly full — free space or clone before OS updates." if disk_sev != Severity.OK else None,
            )
        )
    except OSError:
        pass

    return checks


def _run_linux_bench_macos(audit: AuditLogger) -> list[DiagnosticCheck]:
    """Detect attached Macs (DFU/Recovery/Target Disk Mode) and APFS/HFS+ drives from a Linux bench."""
    checks: list[DiagnosticCheck] = []
    lsusb_bin = shutil.which("lsusb")
    lsblk_bin = shutil.which("lsblk")

    def _scan_usb() -> tuple[bool, str, str, bool]:
        return _run_tool([lsusb_bin], audit) if lsusb_bin else (False, "", "lsusb missing", False)

    def _scan_blk() -> tuple[bool, str, str, bool]:
        if not lsblk_bin:
            return (False, "", "lsblk missing", False)
        return _run_tool([lsblk_bin, "-J", "-o", "NAME,PATH,SIZE,TYPE,FSTYPE,MOUNTPOINT,MODEL,SERIAL"], audit)

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_usb = pool.submit(_scan_usb)
        f_blk = pool.submit(_scan_blk)
        usb_ok, usb_out, usb_err, usb_io = f_usb.result()
        blk_ok, blk_out, blk_err, blk_io = f_blk.result()

    if usb_io or blk_io:
        checks.append(
            DiagnosticCheck(
                name="macos_bench_io",
                category=CATEGORY,
                check_type="safety",
                status=Severity.HALT,
                summary="Hardware I/O error scanning USB/block buses for attached Mac media.",
                details={"usb_stderr": usb_err.strip(), "blk_stderr": blk_err.strip()},
                recommendation="HALT per AGENT.md: inspect USB-C/Thunderbolt cable and enclosure.",
            )
        )
        return checks

    apple_usb: list[dict[str, str]] = []
    if usb_ok:
        for line in usb_out.splitlines():
            m = _APPLE_USB_RE.search(line)
            if m:
                pid = m.group(1).lower()
                desc = m.group(2).strip()
                apple_usb.append({"product_id": pid, "mode": _APPLE_MODES.get(pid, "Apple USB Device"), "description": desc})

    if apple_usb:
        dfu_or_rec = any(item["product_id"] in {"1227", "1281"} for item in apple_usb)
        checks.append(
            DiagnosticCheck(
                name="macos_usb_detection",
                category=CATEGORY,
                check_type="hardware",
                status=Severity.WARN if dfu_or_rec else Severity.OK,
                summary=f"Detected {len(apple_usb)} Apple USB endpoint(s): {', '.join(i['mode'] for i in apple_usb[:3])}",
                details={"apple_usb_devices": apple_usb},
                recommendation="Mac/Apple device in DFU or Recovery mode — verify customer data backup before restore." if dfu_or_rec else None,
            )
        )
    else:
        checks.append(
            DiagnosticCheck(
                name="macos_usb_detection",
                category=CATEGORY,
                check_type="hardware",
                status=Severity.WARN if lsusb_bin else Severity.UNKNOWN,
                summary="No Mac/Apple USB device detected on Linux bench." if lsusb_bin else "`lsusb` not installed — install `usbutils` to detect Mac USB/DFU/Target Disk connections.",
                recommendation="Connect Mac via Target Disk Mode / USB-C DFU port, or run `la-diag` directly on macOS.",
            )
        )

    apfs_vols: list[dict[str, object]] = []
    if blk_ok and blk_out.strip():
        try:
            data = json.loads(blk_out)

            def _walk(nodes: list[dict[str, object]]) -> None:
                for node in nodes:
                    fstype = str(node.get("fstype") or "").lower()
                    if fstype in {"apfs", "hfsplus", "hfs"}:
                        apfs_vols.append(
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
                        _walk(children)

            _walk(data.get("blockdevices", []))
        except json.JSONDecodeError:
            pass

    if apfs_vols:
        checks.append(
            DiagnosticCheck(
                name="macos_apfs_volumes",
                category=CATEGORY,
                check_type="software",
                status=Severity.OK,
                summary=f"Detected {len(apfs_vols)} macOS APFS/HFS+ volume(s) (read-only metadata).",
                details={"volumes": apfs_vols},
                recommendation="Keep APFS/HFS+ volumes unmounted or read-only (`-o ro`); image before recovery.",
            )
        )
    else:
        checks.append(
            DiagnosticCheck(
                name="macos_apfs_volumes",
                category=CATEGORY,
                check_type="software",
                status=Severity.OK,
                summary="No external APFS/HFS+ partitions attached to bench.",
                details={"volumes": []},
            )
        )

    return checks


def run_macos_triage(audit: AuditLogger) -> list[DiagnosticCheck]:
    """Run rapid read-only macOS diagnostics (auto-adapts to native macOS vs Linux bench)."""
    if platform.system() == "Darwin":
        return _run_native_macos(audit)
    return _run_linux_bench_macos(audit)

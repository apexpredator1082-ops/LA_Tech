"""Read-only PS4 (Orbis OS / FreeBSD) bench triage via UART adapter, USB bus, and SATA drive metadata."""

from __future__ import annotations

import glob
import json
import shutil
from concurrent.futures import ThreadPoolExecutor

from diagnosis.core.audit import AuditLogger
from diagnosis.core.models import DiagnosticCheck, Severity
from diagnosis.core.safety import CommandResult, CommandTimeoutError, run_readonly
from diagnosis.ps5.triage import read_uart_passive

CATEGORY = "ps4"

UART_BRIDGE_SIGNATURES: tuple[tuple[str, str], ...] = (
    ("0403:", "FTDI USB-UART Bridge"),
    ("10c4:ea60", "Silicon Labs CP210x USB-UART Bridge"),
    ("1a86:7523", "WCH CH340 USB-UART Bridge"),
    ("067b:2303", "Prolific PL2303 USB-UART Bridge"),
)


def _scan_buses(audit: AuditLogger) -> tuple[CommandResult | None, CommandResult | None]:
    lsusb_bin = shutil.which("lsusb")
    lsblk_bin = shutil.which("lsblk")

    def _safe_run(cmd: list[str] | None) -> CommandResult | None:
        if not cmd:
            return None
        try:
            return run_readonly(cmd, audit=audit, category=CATEGORY, timeout=4)
        except (CommandTimeoutError, OSError):
            return None

    usb_cmd = [lsusb_bin] if lsusb_bin else None
    blk_cmd = [lsblk_bin, "-J", "-o", "NAME,PATH,SIZE,TYPE,TRAN,MODEL,SERIAL"] if lsblk_bin else None
    with ThreadPoolExecutor(max_workers=2) as pool:
        f_usb = pool.submit(_safe_run, usb_cmd)
        f_blk = pool.submit(_safe_run, blk_cmd)
        return f_usb.result(), f_blk.result()


def _parse_usb_lines(usb_res: CommandResult | None) -> tuple[list[dict[str, str]], list[str]]:
    detected_bridges: list[dict[str, str]] = []
    sony_usb: list[str] = []
    if not (usb_res and usb_res.exit_code == 0):
        return detected_bridges, sony_usb
    for line in usb_res.stdout.splitlines():
        low = line.lower()
        if "054c:" in low or "sony" in low:
            sony_usb.append(line.strip())
        for sig, label in UART_BRIDGE_SIGNATURES:
            if sig in low:
                detected_bridges.append({"adapter": label, "raw": line.strip()})
    return detected_bridges, sony_usb


def _parse_sata_drives(blk_res: CommandResult | None) -> list[dict[str, object]]:
    if not (blk_res and blk_res.exit_code == 0 and blk_res.stdout.strip()):
        return []
    try:
        devs = json.loads(blk_res.stdout).get("blockdevices", [])
    except json.JSONDecodeError:
        return []
    return [
        {
            "path": dev.get("path") or f"/dev/{dev.get('name')}",
            "size": dev.get("size"),
            "tran": str(dev.get("tran") or "").lower(),
            "model": dev.get("model"),
        }
        for dev in devs
        if dev.get("type") == "disk" and str(dev.get("tran") or "").lower() in {"sata", "usb"}
    ]


def _check_smart_health(drives: list[dict[str, object]], audit: AuditLogger) -> DiagnosticCheck | None:
    smart_bin = shutil.which("smartctl")
    if not smart_bin or not drives:
        return None
    results: list[dict[str, str]] = []
    worst = Severity.OK
    for drv in drives[:3]:
        path = str(drv.get("path") or "")
        if not path.startswith("/dev/"):
            continue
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
            state = f"unavailable (exit {res.exit_code})"
        results.append({"path": path, "smart_health": state})
    if not results:
        return None
    return DiagnosticCheck(
        name="ps4_drive_smart",
        category=CATEGORY,
        check_type="hardware",
        status=worst,
        summary="; ".join(f"{r['path']}: {r['smart_health']}" for r in results),
        details={"drives": results},
        recommendation="SMART health FAILED on docked drive — route to data_recovery before replacing with a 2.5\" SSD."
        if worst == Severity.CRITICAL
        else None,
    )


def run_ps4_triage(audit: AuditLogger) -> list[DiagnosticCheck]:
    """Run read-only PS4 / Slim / Pro bench readiness & UART/USB/SATA inspection."""
    serial_ports = sorted(glob.glob("/dev/ttyUSB*") + glob.glob("/dev/ttyACM*"))
    usb_res, blk_res = _scan_buses(audit)

    if (usb_res and usb_res.io_error_detected) or (blk_res and blk_res.io_error_detected):
        return [
            DiagnosticCheck(
                name="ps4_bus_io",
                category=CATEGORY,
                check_type="safety",
                status=Severity.HALT,
                summary="Hardware I/O error scanning USB/SATA bus for PS4 hardware.",
                recommendation="HALT per AGENT.md: inspect cable, SATA dock, or UART adapter.",
            )
        ]

    detected_bridges, sony_usb = _parse_usb_lines(usb_res)
    uart_ready = bool(serial_ports or detected_bridges)
    uart_sample, uart_note = read_uart_passive(serial_ports[0]) if serial_ports else (None, None)
    uart_check = (
        DiagnosticCheck(
            name="ps4_uart_adapter",
            category=CATEGORY,
            check_type="hardware",
            status=Severity.OK,
            summary=f"UART bench adapter ready: {', '.join(serial_ports) or detected_bridges[0]['adapter']} (115200 8N1 read-only)",
            details={
                "serial_ports": serial_ports,
                "usb_uart_bridges": detected_bridges,
                "baud_rate": 115200,
                "passive_rx_sample": uart_sample[:500] if uart_sample else "",
                "passive_rx_note": uart_note,
            },
        )
        if uart_ready
        else DiagnosticCheck(
            name="ps4_uart_adapter",
            category=CATEGORY,
            check_type="hardware",
            status=Severity.WARN,
            summary="No 3.3V USB-to-TTL UART adapter (/dev/ttyUSB*) detected on bench.",
            details={"serial_ports": [], "usb_uart_bridges": []},
            recommendation="Connect a 3.3V USB-to-TTL UART adapter for PS4 Syscon/Southbridge error-code readout.",
        )
    )

    sata_drives = _parse_sata_drives(blk_res)
    storage_check = DiagnosticCheck(
        name="ps4_storage_and_usb",
        category=CATEGORY,
        check_type="hardware",
        status=Severity.OK,
        summary=f"Sony USB endpoints: {len(sony_usb)} | Bench SATA/USB disks visible: {len(sata_drives)}",
        details={
            "sony_usb_devices": sony_usb,
            "sata_or_usb_disks": sata_drives,
            "os_family": "Orbis OS (FreeBSD-derived)",
            "manual_hint": "PlayStation 4",
        },
        recommendation="Use Hardware Replacement Manuals for 'PlayStation 4 HDMI', 'PlayStation 4 hard drive', or 'PlayStation 4 thermal paste'.",
    )
    out_checks = [uart_check, storage_check]
    smart_chk = _check_smart_health(sata_drives, audit)
    if smart_chk is not None:
        out_checks.append(smart_chk)
    return out_checks

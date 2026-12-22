"""Read-only PS4 (Orbis OS / FreeBSD) bench triage via UART adapter, USB bus, and SATA drive metadata."""

from __future__ import annotations

import glob
import json
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor

from diagnosis.core.audit import AuditLogger
from diagnosis.core.models import DiagnosticCheck, Severity
from diagnosis.core.safety import run_readonly

CATEGORY = "ps4"

UART_BRIDGE_SIGNATURES: tuple[tuple[str, str], ...] = (
    ("0403:", "FTDI USB-UART Bridge"),
    ("10c4:ea60", "Silicon Labs CP210x USB-UART Bridge"),
    ("1a86:7523", "WCH CH340 USB-UART Bridge"),
    ("067b:2303", "Prolific PL2303 USB-UART Bridge"),
)


def run_ps4_triage(audit: AuditLogger) -> list[DiagnosticCheck]:
    """Run read-only PS4 / Slim / Pro bench readiness & UART/USB/SATA inspection."""
    checks: list[DiagnosticCheck] = []
    serial_ports = sorted(glob.glob("/dev/ttyUSB*") + glob.glob("/dev/ttyACM*"))
    lsusb_bin = shutil.which("lsusb")
    lsblk_bin = shutil.which("lsblk")

    def _scan_usb():
        if not lsusb_bin:
            return None
        return run_readonly([lsusb_bin], audit=audit, category=CATEGORY, timeout=4)

    def _scan_blk():
        if not lsblk_bin:
            return None
        return run_readonly([lsblk_bin, "-J", "-o", "NAME,PATH,SIZE,TYPE,TRAN,MODEL,SERIAL"], audit=audit, category=CATEGORY, timeout=4)

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_usb = pool.submit(_scan_usb)
        f_blk = pool.submit(_scan_blk)
        try:
            usb_res = f_usb.result()
        except (subprocess.TimeoutExpired, OSError):
            usb_res = None
        try:
            blk_res = f_blk.result()
        except (subprocess.TimeoutExpired, OSError):
            blk_res = None

    if (usb_res and usb_res.io_error_detected) or (blk_res and blk_res.io_error_detected):
        checks.append(
            DiagnosticCheck(
                name="ps4_bus_io",
                category=CATEGORY,
                check_type="safety",
                status=Severity.HALT,
                summary="Hardware I/O error scanning USB/SATA bus for PS4 hardware.",
                recommendation="HALT per AGENT.md: inspect cable, SATA dock, or UART adapter.",
            )
        )
        return checks

    detected_bridges: list[dict[str, str]] = []
    sony_usb: list[str] = []
    if usb_res and usb_res.exit_code == 0:
        for line in usb_res.stdout.splitlines():
            low = line.lower()
            if "054c:" in low or "sony" in low:
                sony_usb.append(line.strip())
            for sig, label in UART_BRIDGE_SIGNATURES:
                if sig in low:
                    detected_bridges.append({"adapter": label, "raw": line.strip()})

    if serial_ports or detected_bridges:
        checks.append(
            DiagnosticCheck(
                name="ps4_uart_adapter",
                category=CATEGORY,
                check_type="hardware",
                status=Severity.OK,
                summary=f"UART bench adapter ready: {', '.join(serial_ports) or detected_bridges[0]['adapter']} (115200 8N1 read-only)",
                details={"serial_ports": serial_ports, "usb_uart_bridges": detected_bridges, "baud_rate": 115200},
            )
        )
    else:
        checks.append(
            DiagnosticCheck(
                name="ps4_uart_adapter",
                category=CATEGORY,
                check_type="hardware",
                status=Severity.WARN,
                summary="No 3.3V USB-to-TTL UART adapter (/dev/ttyUSB*) detected on bench.",
                details={"serial_ports": [], "usb_uart_bridges": []},
                recommendation="Connect a 3.3V USB-to-TTL UART adapter for PS4 Syscon/Southbridge error-code readout.",
            )
        )

    sata_drives: list[dict[str, object]] = []
    if blk_res and blk_res.exit_code == 0 and blk_res.stdout.strip():
        try:
            for dev in json.loads(blk_res.stdout).get("blockdevices", []):
                tran = str(dev.get("tran") or "").lower()
                if dev.get("type") == "disk" and tran in {"sata", "usb"}:
                    sata_drives.append(
                        {
                            "path": dev.get("path") or f"/dev/{dev.get('name')}",
                            "size": dev.get("size"),
                            "tran": tran,
                            "model": dev.get("model"),
                        }
                    )
        except json.JSONDecodeError:
            pass

    checks.append(
        DiagnosticCheck(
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
    )

    return checks

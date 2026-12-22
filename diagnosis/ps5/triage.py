"""Read-only PS5 (Orbis OS / FreeBSD) bench triage via USB-to-TTL UART adapter & USB bus checks."""

from __future__ import annotations

import glob
import shutil

from diagnosis.core.audit import AuditLogger
from diagnosis.core.models import DiagnosticCheck, Severity
from diagnosis.core.safety import CommandTimeoutError, run_readonly

CATEGORY = "ps5"

# Common USB-to-TTL UART bridge vendor IDs used for reading PS5 Southbridge/EMC UART error codes.
UART_BRIDGE_SIGNATURES: tuple[tuple[str, str], ...] = (
    ("0403:", "FTDI USB-UART Bridge"),
    ("10c4:ea60", "Silicon Labs CP210x USB-UART Bridge"),
    ("1a86:7523", "WCH CH340 USB-UART Bridge"),
    ("067b:2303", "Prolific PL2303 USB-UART Bridge"),
)


def read_uart_passive(port: str, baud: int = 115200, listen_seconds: float = 0.8) -> tuple[str | None, str | None]:
    """Passively listen on a 3.3V UART port (RX only — zero bytes transmitted)."""
    try:
        import serial  # type: ignore[import-not-found]
    except ImportError:
        return None, "pyserial not installed"
    try:
        with serial.Serial(port=port, baudrate=baud, timeout=listen_seconds) as ser:
            raw = ser.read(4096)
        text = raw.decode("utf-8", errors="replace").strip() if raw else ""
        return text, None
    except OSError as exc:
        return None, str(exc)


def run_ps5_triage(audit: AuditLogger) -> list[DiagnosticCheck]:
    """Run read-only PS5 bench readiness & UART/USB detection checks."""
    checks: list[DiagnosticCheck] = []

    serial_ports = sorted(glob.glob("/dev/ttyUSB*") + glob.glob("/dev/ttyACM*"))
    lsusb_bin = shutil.which("lsusb")
    detected_bridges: list[dict[str, str]] = []
    sony_usb: list[str] = []

    if lsusb_bin:
        try:
            res = run_readonly([lsusb_bin], audit=audit, category=CATEGORY, timeout=4)
            if res.io_error_detected:
                checks.append(
                    DiagnosticCheck(
                        name="ps5_usb_bus",
                        category=CATEGORY,
                        check_type="hardware",
                        status=Severity.HALT,
                        summary="USB bus I/O error while scanning for PS5 / UART adapters.",
                        details={"stderr": res.stderr.strip()},
                    )
                )
                return checks
            if res.exit_code == 0:
                for line in res.stdout.splitlines():
                    low = line.lower()
                    if "054c:" in low or "sony" in low:
                        sony_usb.append(line.strip())
                    for sig, label in UART_BRIDGE_SIGNATURES:
                        if sig in low:
                            detected_bridges.append({"adapter": label, "raw": line.strip()})
        except (CommandTimeoutError, OSError):
            pass

    if serial_ports or detected_bridges:
        uart_sample, uart_note = read_uart_passive(serial_ports[0]) if serial_ports else (None, None)
        checks.append(
            DiagnosticCheck(
                name="ps5_uart_adapter",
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
                    "read_only_command_hint": f"screen {serial_ports[0]} 115200" if serial_ports else "Connect UART TX/RX/GND (3.3V) and run read-only errlog dump",
                },
            )
        )
    else:
        checks.append(
            DiagnosticCheck(
                name="ps5_uart_adapter",
                category=CATEGORY,
                check_type="hardware",
                status=Severity.WARN,
                summary="No USB-to-TTL UART adapter (/dev/ttyUSB*) detected on bench.",
                details={"serial_ports": [], "usb_uart_bridges": []},
                recommendation="Connect a 3.3V USB-to-TTL UART adapter (FTDI/CP2102/CH340) to PS5 UART pads for Southbridge error-code readout.",
            )
        )

    checks.append(
        DiagnosticCheck(
            name="ps5_usb_peripherals",
            category=CATEGORY,
            check_type="hardware",
            status=Severity.OK,
            summary=f"Sony/PlayStation USB endpoints detected: {len(sony_usb)}" if sony_usb else "No Sony USB peripheral attached (expected for motherboard UART triage).",
            details={"sony_usb_devices": sony_usb, "os_family": "Orbis OS (FreeBSD-derived)", "manual_hint": "PlayStation 5"},
            recommendation="Use Hardware Replacement Manuals search for 'PlayStation 5 HDMI', 'PlayStation 5 liquid metal', or 'PlayStation 5 power supply'.",
        )
    )

    return checks

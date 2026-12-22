"""Read-only Xbox bench triage — controller/peripheral USB evidence (stdlib sysfs)."""

from __future__ import annotations

import glob

from diagnosis.core.audit import AuditLogger
from diagnosis.core.models import DiagnosticCheck, Severity
from diagnosis.switch.triage import _sysfs_usb_devices

CATEGORY = "xbox"

MICROSOFT_VID = "045e"
CONTROLLER_HINTS = ("controller", "xbox", "gamepad", "pad")


def run_xbox_triage(audit: AuditLogger) -> list[DiagnosticCheck]:
    """Read-only Xbox intake: Microsoft USB peripherals (controllers, wireless adapter)."""
    checks: list[DiagnosticCheck] = []
    devices = _sysfs_usb_devices()
    microsoft = [d for d in devices if d["vid"].lower() == MICROSOFT_VID]
    controllers = [
        d for d in microsoft
        if any(h in (d.get("product") or "").lower() for h in CONTROLLER_HINTS)
    ]

    checks.append(
        DiagnosticCheck(
            name="xbox_controllers",
            category=CATEGORY,
            check_type="hardware",
            status=Severity.OK if controllers else Severity.WARN,
            summary=f"Xbox/Microsoft controllers detected: {len(controllers)}"
            if controllers
            else "No Xbox controller on USB bus (customer fault may be wireless/battery — pair or cable it and re-scan).",
            details={
                "controllers": [
                    {"sig": d["sig"], "product": d.get("product") or "unlabeled", "path": d["path"]}
                    for d in controllers
                ],
                "vid": MICROSOFT_VID,
            },
            recommendation="For stick drift or button faults, search manuals: 'Xbox controller potentiometer/joystick module replacement'." if not controllers else None,
        )
    )

    others = [d for d in microsoft if d not in controllers]
    checks.append(
        DiagnosticCheck(
            name="xbox_peripherals",
            category=CATEGORY,
            check_type="hardware",
            status=Severity.OK,
            summary=f"Other Microsoft USB peripherals detected: {len(others)}"
            if others
            else "No other Microsoft USB peripherals on bus (normal for a single-controller intake).",
            details={"others": [d["sig"] for d in others]},
        )
    )

    checks.append(
        DiagnosticCheck(
            name="xbox_bus_scan",
            category=CATEGORY,
            check_type="hardware",
            status=Severity.OK,
            summary=f"USB bus scanned read-only via sysfs: {len(devices)} device endpoint(s) total.",
            details={"mode": "sysfs read-only"},
            recommendation=(
                "Console-side faults (GPU/HDMI/board) aren't USB-visible: image-drive/HDMI diagnostics are "
                "separate work orders — do not attempt console repair operations without HITL approval."
            )
            if not controllers
            else None,
        )
    )
    return checks

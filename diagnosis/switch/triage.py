"""Read-only Nintendo Switch bench triage via sysfs USB enumeration (stdlib only)."""

from __future__ import annotations

import glob

from diagnosis.core.audit import AuditLogger
from diagnosis.core.models import DiagnosticCheck, Severity

CATEGORY = "switch"

# USB signature table (vendorId:productId, description).
SIGNATURES: tuple[tuple[str, str, str], ...] = (
    ("057e:2000", "console", "Nintendo Switch console (normal USB mode)"),
    ("0955:7321", "rcm", "Tegra RCM / APX recovery mode (console failed to boot Horizon OS)"),
    ("057e:2009", "controller", "Nintendo Switch Pro Controller"),
    ("057e:2006", "controller", "Joy-Con (L)"),
    ("057e:2007", "controller", "Joy-Con (R)"),
)


def _sysfs_usb_devices() -> list[dict[str, str]]:
    """Enumerate top-level USB devices read-only from sysfs (no lsusb binary required)."""
    devices: list[dict[str, str]] = []
    for dev_path in glob.glob("/sys/bus/usb/devices/*"):
        name = dev_path.rsplit("/", 1)[-1]
        if ":" in name:  # USB interface entries (e.g. 1-1:1.0) do not hold idVendor/idProduct
            continue
        try:
            with open(f"{dev_path}/idVendor", "r", encoding="utf-8", errors="ignore") as fh:
                vendor = fh.read().strip()
            if not vendor:
                continue
            with open(f"{dev_path}/idProduct", "r", encoding="utf-8", errors="ignore") as fh:
                product = fh.read().strip()
            product_name = ""
            try:
                with open(f"{dev_path}/product", "r", encoding="utf-8", errors="ignore") as fh:
                    product_name = fh.read().strip()
            except OSError:
                pass
            devices.append(
                {
                    "path": name,
                    "vid": vendor,
                    "pid": product,
                    "sig": f"{vendor.lower()}:{product.lower()}",
                    "product": product_name,
                }
            )
        except OSError:
            continue  # device vanished mid-scan — read-only and tolerant by design
    return devices


def run_switch_triage(audit: AuditLogger) -> list[DiagnosticCheck]:
    """Read-only Nintendo Switch bus scan: console mode, RCM state, controllers."""
    checks: list[DiagnosticCheck] = []
    devices = _sysfs_usb_devices()
    hits: dict[str, list[dict[str, str]]] = {}
    for dev in devices:
        for sig, kind, label in SIGNATURES:
            if dev["sig"] == sig:
                dev["label"] = label
                hits.setdefault(kind, []).append(dev)

    rcm = hits.get("rcm", [])
    consoles = hits.get("console", [])
    controllers = hits.get("controller", [])

    if rcm:
        checks.append(
            DiagnosticCheck(
                name="switch_mode",
                category=CATEGORY,
                check_type="hardware",
                status=Severity.WARN,
                summary="Switch detected in Tegra RCM/APX recovery mode — boot chain fault or crash during update.",
                details={"devices": [{k: d[k] for k in ("path", "sig")} for d in rcm]},
                recommendation=(
                    "RCM state is diagnostic evidence only. Do NOT inject payloads — request HITL approval "
                    "for any further investigation (check fusee-gelee trigger causes: Joy-Con boot loop, corrupted update)."
                ),
            )
        )
    elif consoles:
        checks.append(
            DiagnosticCheck(
                name="switch_mode",
                category=CATEGORY,
                check_type="hardware",
                status=Severity.OK,
                summary=f"Nintendo Switch console present in normal USB mode ({len(consoles)} endpoint).",
                details={"devices": [{k: d[k] for k in ("path", "sig", "product")} for d in consoles]},
            )
        )
    else:
        checks.append(
            DiagnosticCheck(
                name="switch_mode",
                category=CATEGORY,
                check_type="hardware",
                status=Severity.WARN,
                summary="No Nintendo Switch console or Tegra RCM device found on USB bus.",
                recommendation="Connect the dock or a USB-C cable; if in RCM the console shows a black screen with no charging animation.",
            )
        )

    checks.append(
        DiagnosticCheck(
            name="switch_controllers",
            category=CATEGORY,
            check_type="hardware",
            status=Severity.OK,
            summary=f"Nintendo controllers detected: {len(controllers)}" if controllers
            else "No Joy-Con/Pro Controller endpoints detected (normal unless diagnosing input faults).",
            details={"controllers": [d["label"] for d in controllers]},
            recommendation="For 'Joy-Con drift' or input faults, search manuals: 'Nintendo Switch Joy-Con stick replacement'." if not controllers else None,
        )
    )

    total = len(devices)
    checks.append(
        DiagnosticCheck(
            name="switch_usb_bus",
            category=CATEGORY,
            check_type="hardware",
            status=Severity.OK,
            summary=f"USB bus scanned read-only via sysfs: {total} device endpoint(s) total.",
            details={"mode": "sysfs read-only", "total_entries": total},
        )
    )
    return checks

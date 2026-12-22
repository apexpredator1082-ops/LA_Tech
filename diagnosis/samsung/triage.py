"""Read-only Samsung (Galaxy) bench triage — extends base Android with Knox/CSC evidence."""

from __future__ import annotations

import shutil
from concurrent.futures import ThreadPoolExecutor

from diagnosis.core.audit import AuditLogger
from diagnosis.core.models import DiagnosticCheck, Severity
from diagnosis.core.safety import run_readonly
from diagnosis.switch.triage import _sysfs_usb_devices

CATEGORY = "samsung"
SAMSUNG_VID = "04e8"
ODIN_PIDS = {"685d", "6601"}


def _check_samsung_usb_odin() -> DiagnosticCheck | None:
    """Detect Samsung USB endpoints (including Download/Odin mode) read-only via sysfs."""
    sam_devs = [d for d in _sysfs_usb_devices() if d.get("vid", "").lower() == SAMSUNG_VID]
    if not sam_devs:
        return None
    odin_hits = [d for d in sam_devs if d.get("pid", "").lower() in ODIN_PIDS]
    if odin_hits:
        return DiagnosticCheck(
            name="samsung_odin_mode",
            category=CATEGORY,
            check_type="software",
            status=Severity.WARN,
            summary=f"Samsung device detected in Download / Odin mode ({odin_hits[0]['sig']}).",
            details={"odin_devices": odin_hits},
            recommendation="Device is in Download/Odin mode (failed boot or stuck volume key) — do NOT flash without explicit HITL customer approval.",
        )
    return DiagnosticCheck(
        name="samsung_usb_bus",
        category=CATEGORY,
        check_type="hardware",
        status=Severity.OK,
        summary=f"Detected {len(sam_devs)} Samsung USB endpoint(s) on bench bus.",
        details={"usb_devices": sam_devs},
    )


def _adb_tool(cmd: list[str], audit: AuditLogger, timeout: int = 5) -> tuple[bool, str, str]:
    """Execute one read-only adb command scoped to the samsung category."""
    try:
        res = run_readonly(cmd, audit=audit, category=CATEGORY, timeout=timeout)
        return (res.exit_code == 0, res.stdout, res.stderr)
    except FileNotFoundError:
        return (False, "", f"Missing tool: {cmd[0]}")


def _parse_props(props_out: str) -> dict[str, str]:
    props: dict[str, str] = {}
    for line in props_out.splitlines():
        m_line = line.strip()
        if m_line.startswith("[") and "]: [" in m_line:
            key, _, val = m_line.partition("]: [")
            props[key.lstrip("[")] = val.rstrip("]")
    return props


def _build_samsung_battery(serial: str, bat_out: str) -> DiagnosticCheck:
    bat = {k.strip(): v.strip() for ln in bat_out.splitlines() if ":" in ln for k, _, v in [ln.partition(":")]}
    level = int(bat["level"]) if bat.get("level", "").isdigit() else None
    temp_c = round(int(bat["temperature"]) / 10.0, 1) if bat.get("temperature", "").isdigit() else None
    sev = Severity.OK
    rec = None
    if temp_c is not None and temp_c >= 45.0:
        sev = Severity.CRITICAL
        rec = f"Battery temperature elevated ({temp_c}C): inspect for thermal/charging fault."
    elif level is not None and level <= 15:
        sev = Severity.WARN
        rec = "Battery low (<=15%): connect reliable charger."
    return DiagnosticCheck(
        name=f"samsung_battery_{serial[:10]}",
        category=CATEGORY,
        check_type="hardware",
        status=sev,
        summary=f"Battery: {level if level is not None else '?'}% | Temp: {temp_c if temp_c is not None else '?'}C",
        details={"level": level, "temp_c": temp_c},
        recommendation=rec,
    )


def _build_samsung_storage(serial: str, df_out: str) -> DiagnosticCheck:
    lines = [ln.strip() for ln in df_out.splitlines() if ln.strip()]
    data_line = lines[-1] if len(lines) >= 2 else lines[0]
    pct = next((int(tok[:-1]) for tok in data_line.split() if tok.endswith("%") and tok[:-1].isdigit()), None)
    df_sev = (
        Severity.CRITICAL
        if (pct is not None and pct >= 95)
        else (Severity.WARN if (pct is not None and pct >= 85) else Severity.OK)
    )
    return DiagnosticCheck(
        name=f"samsung_storage_{serial[:10]}",
        category=CATEGORY,
        check_type="software",
        status=df_sev,
        summary=f"/data usage: {pct}%" if pct is not None else data_line,
        details={"df_line": data_line, "used_pct": pct},
        recommendation="Userdata nearly full — back up customer data before updates." if df_sev != Severity.OK else None,
    )


def _inspect_samsung_device(adb_bin: str, serial: str, audit: AuditLogger) -> list[DiagnosticCheck]:
    with ThreadPoolExecutor(max_workers=3) as pool:
        f_props = pool.submit(_adb_tool, [adb_bin, "-s", serial, "shell", "getprop"], audit)
        f_bat = pool.submit(_adb_tool, [adb_bin, "-s", serial, "shell", "dumpsys", "battery"], audit)
        f_df = pool.submit(_adb_tool, [adb_bin, "-s", serial, "shell", "df", "-h", "/data"], audit)
        _, props_out, _ = f_props.result()
        bat_ok, bat_out, _ = f_bat.result()
        df_ok, df_out, _ = f_df.result()

    props = _parse_props(props_out)
    brand = props.get("ro.product.brand", "") or props.get("ro.product.manufacturer", "")
    model = props.get("ro.product.model") or "Samsung Device"
    csc = props.get("ro.csc.country_code") or props.get("ro.csc.sales_code") or "?"
    vb = props.get("ro.boot.verifiedbootstate") or "unknown"
    warranty_bit = props.get("ro.boot.warranty_bit") or props.get("ro.warranty_bit") or ""
    knox_tripped = warranty_bit.lower().rstrip("0") in {"1", "0x1"}

    checks: list[DiagnosticCheck] = [
        DiagnosticCheck(
            name=f"samsung_identity_{serial[:10]}",
            category=CATEGORY,
            check_type="software",
            status=Severity.WARN if brand.lower() != "samsung" else Severity.OK,
            summary=f"{model} | CSC: {csc} | verifiedboot={vb}",
            details={
                "serial": serial,
                "brand": brand or "unknown",
                "model": model,
                "csc_region": csc,
                "verified_boot": vb,
            },
            recommendation=None
            if brand.lower() == "samsung"
            else f"USB device reports brand '{brand or '?'}' — route to generic Android triage instead.",
        ),
        DiagnosticCheck(
            name=f"samsung_knox_{serial[:10]}",
            category=CATEGORY,
            check_type="safety",
            status=Severity.WARN if knox_tripped else Severity.OK,
            summary=(
                f"Knox warranty eFuse BLOWN (warranty_bit={warranty_bit}) — Samsung warranty likely void; common after custom flash/root."
                if knox_tripped
                else f"Knox warranty eFuse intact (warranty_bit={warranty_bit or '0'})"
            ),
            details={"warranty_bit": warranty_bit, "knox_tripped": knox_tripped},
            recommendation=(
                "Record as evidence of prior root/custom firmware; verify boot chain before any service intervention."
                if knox_tripped
                else None
            ),
        ),
    ]
    if bat_ok and bat_out.strip():
        checks.append(_build_samsung_battery(serial, bat_out))
    if df_ok and df_out.strip():
        checks.append(_build_samsung_storage(serial, df_out))
    return checks


def run_samsung_triage(audit: AuditLogger) -> list[DiagnosticCheck]:
    """Rapid read-only Samsung intake: identity, Knox warranty eFuse, battery, storage."""
    adb_bin = shutil.which("adb")
    if not adb_bin:
        return [
            DiagnosticCheck(
                name="samsung_tooling",
                category=CATEGORY,
                check_type="software",
                status=Severity.WARN,
                summary="`adb` not found in PATH — Samsung triage unavailable.",
                recommendation="Install android-tools-adb, then re-run the bench scan.",
            )
        ]

    ok, out, err = _adb_tool([adb_bin, "devices", "-l"], audit)
    if not ok:
        return [
            DiagnosticCheck(
                name="samsung_adb_server",
                category=CATEGORY,
                check_type="software",
                status=Severity.WARN,
                summary=f"ADB query error: {err.strip() or 'unknown'}",
            )
        ]

    devices = [parts[0] for ln in out.splitlines() if len(parts := ln.split()) >= 2 and parts[1] == "device"]
    unauthorized = [ln.split()[0] for ln in out.splitlines() if "unauthorized" in ln]

    checks: list[DiagnosticCheck] = [
        DiagnosticCheck(
            name=f"samsung_state_{serial[:10]}",
            category=CATEGORY,
            check_type="software",
            status=Severity.WARN,
            summary=f"Samsung USB device {serial} is UNAUTHORIZED — accept the 'Allow USB debugging' RSA prompt on the screen.",
        )
        for serial in unauthorized
    ]
    for serial in devices:
        checks.extend(_inspect_samsung_device(adb_bin, serial, audit))
    usb_chk = _check_samsung_usb_odin()
    if usb_chk is not None:
        checks.append(usb_chk)
    return checks

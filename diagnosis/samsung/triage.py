"""Read-only Samsung (Galaxy) bench triage — extends base Android with Knox/CSC evidence."""

from __future__ import annotations

import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor

from diagnosis.core.audit import AuditLogger
from diagnosis.core.models import DiagnosticCheck, Severity
from diagnosis.core.safety import run_readonly

CATEGORY = "samsung"


def _adb_tool(cmd: list[str], audit: AuditLogger, timeout: int = 5) -> tuple[bool, str, str]:
    """Execute one read-only abd command scoped to the samsung category."""
    try:
        res = run_readonly(cmd, audit=audit, category=CATEGORY, timeout=timeout)
        return (res.exit_code == 0, res.stdout, res.stderr)
    except FileNotFoundError:
        return (False, "", f"Missing tool: {cmd[0]}")


def run_samsung_triage(audit: AuditLogger) -> list[DiagnosticCheck]:
    """Rapid read-only Samsung intake: identity, Knox warranty eFuse, battery, storage."""
    checks: list[DiagnosticCheck] = []
    adb_bin = shutil.which("adb")

    if not adb_bin:
        checks.append(
            DiagnosticCheck(
                name="samsung_tooling",
                category=CATEGORY,
                check_type="software",
                status=Severity.WARN,
                summary="`adb` not found in PATH — Samsung triage unavailable.",
                recommendation="Install android-tools-adb, then re-run the bench scan.",
            )
        )
        return checks

    # Enumerate devices read-only
    ok, out, err = _adb_tool([adb_bin, "devices", "-l"], audit)
    if not ok:
        checks.append(
            DiagnosticCheck(
                name="samsung_adb_server",
                category=CATEGORY,
                check_type="software",
                status=Severity.WARN,
                summary=f"ADB query error: {err.strip() or 'unknown'}",
            )
        )
        return checks

    devices: list[tuple[str, str, str]] = []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "device":
            model = next((p for p in parts[2:] if p.startswith("model:")), "").replace("model:", "")
            devices.append((parts[0], parts[1], model))
    unauthorized = [p.split()[0] for line in out.splitlines() if "unauthorized" in line for p in [line]]

    for serial in unauthorized:
        checks.append(
            DiagnosticCheck(
                name=f"samsung_state_{serial[:10]}",
                category=CATEGORY,
                check_type="software",
                status=Severity.WARN,
                summary=f"Samsung USB device {serial} is UNAUTHORIZED — accept the 'Allow USB debugging' RSA prompt on the screen.",
            )
        )

    for serial, _state, _model in devices:
        with ThreadPoolExecutor(max_workers=3) as pool:
            f_props = pool.submit(_adb_tool, [adb_bin, "-s", serial, "shell", "getprop"], audit)
            f_bat = pool.submit(_adb_tool, [adb_bin, "-s", serial, "shell", "dumpsys", "battery"], audit)
            f_df = pool.submit(_adb_tool, [adb_bin, "-s", serial, "shell", "df", "-h", "/data"], audit)
            _, props_out, _ = f_props.result()
            bat_ok, bat_out, _ = f_bat.result()
            df_ok, df_out, _ = f_df.result()

        props: dict[str, str] = {}
        for line in props_out.splitlines():
            m_line = line.strip()
            if m_line.startswith("[") and "]: [" in m_line:
                key, _, val = m_line.partition("]: [")
                props[key.lstrip("[")] = val.rstrip("]")

        brand = props.get("ro.product.brand", "") or props.get("ro.product.manufacturer", "")
        model = props.get("ro.product.model") or "Samsung Device"
        csc = props.get("ro.csc.country_code") or props.get("ro.csc.sales_code") or "?"
        vb = props.get("ro.boot.verifiedbootstate") or "unknown"
        warranty_bit = props.get("ro.boot.warranty_bit") or props.get("ro.warranty_bit") or ""
        checks.append(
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
                recommendation=None if brand.lower() == "samsung"
                else f"USB device reports brand '{brand or '?'}' — route to generic Android triage instead.",
            )
        )

        knox_tripped = warranty_bit.lower().rstrip("0") in {"1", "0x1"}
        checks.append(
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
            )
        )

        # Battery (same parser contract as base Android)
        if bat_ok and bat_out.strip():
            bat: dict[str, str] = {}
            for line in bat_out.splitlines():
                if ":" in line:
                    k, _, v = line.partition(":")
                    bat[k.strip()] = v.strip()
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
            checks.append(
                DiagnosticCheck(
                    name=f"samsung_battery_{serial[:10]}",
                    category=CATEGORY,
                    check_type="hardware",
                    status=sev,
                    summary=f"Battery: {level if level is not None else '?'}% | Temp: {temp_c if temp_c is not None else '?'}C",
                    details={"level": level, "temp_c": temp_c},
                    recommendation=rec,
                )
            )

        # /data storage
        if df_ok and df_out.strip():
            lines = [ln.strip() for ln in df_out.splitlines() if ln.strip()]
            data_line = lines[-1] if len(lines) >= 2 else lines[0]
            pct = None
            for tok in data_line.split():
                if tok.endswith("%") and tok[:-1].isdigit():
                    pct = int(tok[:-1])
                    break
            df_sev = Severity.CRITICAL if (pct is not None and pct >= 95) else (Severity.WARN if (pct is not None and pct >= 85) else Severity.OK)
            checks.append(
                DiagnosticCheck(
                    name=f"samsung_storage_{serial[:10]}",
                    category=CATEGORY,
                    check_type="software",
                    status=df_sev,
                    summary=f"/data usage: {pct}%" if pct is not None else data_line,
                    details={"df_line": data_line, "used_pct": pct},
                    recommendation="Userdata nearly full — back up customer data before updates." if df_sev != Severity.OK else None,
                )
            )

    return checks

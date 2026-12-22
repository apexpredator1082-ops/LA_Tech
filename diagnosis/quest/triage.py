"""Read-only Meta Quest (Oculus) headset triage via adb — VR bench intake."""

from __future__ import annotations

import shutil
from concurrent.futures import ThreadPoolExecutor

from diagnosis.core.audit import AuditLogger
from diagnosis.core.models import DiagnosticCheck, Severity
from diagnosis.core.safety import run_readonly

CATEGORY = "quest"

QUEST_BRANDS = ("oculus", "meta", "facebook")


def _adb_tool(cmd: list[str], audit: AuditLogger, timeout: int = 5) -> tuple[bool, str, str]:
    try:
        res = run_readonly(cmd, audit=audit, category=CATEGORY, timeout=timeout)
        return (res.exit_code == 0, res.stdout, res.stderr)
    except FileNotFoundError:
        return (False, "", f"Missing tool: {cmd[0]}")


def run_quest_triage(audit: AuditLogger) -> list[DiagnosticCheck]:
    """Rapid read-only Quest intake: headset identity, battery/thermal, storage."""
    checks: list[DiagnosticCheck] = []
    adb_bin = shutil.which("adb")

    if not adb_bin:
        checks.append(
            DiagnosticCheck(
                name="quest_tooling",
                category=CATEGORY,
                check_type="software",
                status=Severity.WARN,
                summary="`adb` not found in PATH — Quest triage unavailable.",
                recommendation="Install android-tools-adb, enable USB debugging in Quest Developer Hub, then re-scan.",
            )
        )
        return checks

    ok, out, err = _adb_tool([adb_bin, "devices", "-l"], audit)
    if not ok:
        checks.append(
            DiagnosticCheck(
                name="quest_adb_server",
                category=CATEGORY,
                check_type="software",
                status=Severity.WARN,
                summary=f"ADB query error: {err.strip() or 'unknown'}",
            )
        )
        return checks

    devices: list[tuple[str, str]] = []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "device":
            devices.append((parts[0], parts[1]))
    unauthorized = [line.split()[0] for line in out.splitlines() if "unauthorized" in line]

    for serial in unauthorized:
        checks.append(
            DiagnosticCheck(
                name=f"quest_state_{serial[:10]}",
                category=CATEGORY,
                check_type="software",
                status=Severity.WARN,
                summary=f"Quest {serial} UNAUTHORIZED — accept 'Allow USB debugging' inside the headset",
                recommendation="Put on the headset to accept the RSA prompt, or enable Developer Mode in the Meta Horizon app.",
            )
        )

    for serial, _state in devices:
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

        brand = (props.get("ro.product.brand") or "").lower()
        model = props.get("ro.product.model") or "Quest Headset"
        release = props.get("ro.build.version.release") or "?"
        patch = props.get("ro.build.version.security_patch") or "?"
        vb = props.get("ro.boot.verifiedbootstate") or "unknown"

        is_quest = any(b in brand for b in QUEST_BRANDS) or "quest" in model.lower()
        checks.append(
            DiagnosticCheck(
                name=f"quest_identity_{serial[:10]}",
                category=CATEGORY,
                check_type="software",
                status=Severity.OK if is_quest else Severity.WARN,
                summary=f"{model} | Android {release} (security patch {patch}) | verifiedboot={vb}",
                details={
                    "serial": serial,
                    "brand": brand or "unknown",
                    "model": model,
                    "android_release": release,
                    "security_patch": patch,
                    "verified_boot": vb,
                    "is_quest": is_quest,
                },
                recommendation=None if is_quest
                else f"Device reports brand '{brand or '?'}' — route to generic Android triage instead.",
            )
        )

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
            # Quest headsets on charge during repair can read hot; ~46C+ is fault territory.
            if temp_c is not None and temp_c >= 46.0:
                sev = Severity.CRITICAL
                rec = f"Battery temperature elevated ({temp_c}C): inspect faceplate charging contacts and battery pack."
            elif level is not None and level <= 15:
                sev = Severity.WARN
                rec = "Headset battery low (<=15%): place on charging headrest/dock."
            checks.append(
                DiagnosticCheck(
                    name=f"quest_battery_{serial[:10]}",
                    category=CATEGORY,
                    check_type="hardware",
                    status=sev,
                    summary=f"Battery: {level if level is not None else '?'}% | Temp: {temp_c if temp_c is not None else '?'}C",
                    details={"level": level, "temp_c": temp_c},
                    recommendation=rec,
                )
            )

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
                    name=f"quest_storage_{serial[:10]}",
                    category=CATEGORY,
                    check_type="software",
                    status=df_sev,
                    summary=f"/data usage: {pct}%" if pct is not None else data_line,
                    details={"df_line": data_line, "used_pct": pct},
                    recommendation="Storage nearly full — offload game data before Horizon OS updates." if df_sev != Severity.OK else None,
                )
            )

    return checks

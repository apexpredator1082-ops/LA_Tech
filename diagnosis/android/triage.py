"""Read-only Android intake diagnostics via adb and fastboot."""

from __future__ import annotations

import shutil
import subprocess

from diagnosis.core.audit import AuditLogger
from diagnosis.core.models import DiagnosticCheck, Severity
from diagnosis.core.safety import run_readonly

CATEGORY = "android"


def _run_tool(cmd: list[str], audit: AuditLogger, target_path: str | None = None) -> tuple[bool, str, str, bool]:
    """Execute a read-only Android CLI command safely."""
    try:
        res = run_readonly(cmd, audit=audit, category=CATEGORY, target_path=target_path, timeout=12)
        return (res.exit_code == 0, res.stdout, res.stderr, res.io_error_detected)
    except FileNotFoundError:
        return (False, "", f"Missing tool: {cmd[0]}", False)
    except subprocess.TimeoutExpired:
        return (False, "", f"Timed out running {' '.join(cmd)}", False)


def _parse_adb_devices(output: str) -> list[tuple[str, str, str]]:
    """Parse `adb devices -l` into (serial, state, info)."""
    devices: list[tuple[str, str, str]] = []
    for line in output.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("List of devices"):
            continue
        parts = stripped.split(None, 2)
        if len(parts) >= 2:
            serial = parts[0]
            state = parts[1]
            extra = parts[2] if len(parts) > 2 else ""
            devices.append((serial, state, extra))
    return devices


def _parse_battery(output: str) -> dict[str, str]:
    """Extract key: value pairs from `dumpsys battery`."""
    parsed: dict[str, str] = {}
    for line in output.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            parsed[k.strip()] = v.strip()
    return parsed


def run_android_triage(audit: AuditLogger) -> list[DiagnosticCheck]:
    """Run rapid read-only Android triage via adb and fastboot."""
    checks: list[DiagnosticCheck] = []
    adb_bin = shutil.which("adb")
    fastboot_bin = shutil.which("fastboot")

    if not adb_bin and not fastboot_bin:
        checks.append(
            DiagnosticCheck(
                name="android_tooling",
                category=CATEGORY,
                status=Severity.WARN,
                summary="Neither `adb` nor `fastboot` found in PATH.",
                recommendation="Install android-tools (`pkg install android-tools`).",
            )
        )
        return checks

    adb_devices: list[tuple[str, str, str]] = []
    if adb_bin:
        ok, out, err, io_err = _run_tool([adb_bin, "devices", "-l"], audit)
        if io_err:
            checks.append(
                DiagnosticCheck(
                    name="android_adb_bus",
                    category=CATEGORY,
                    status=Severity.HALT,
                    summary="USB/I/O error communicating with ADB daemon.",
                    details={"stderr": err.strip()},
                )
            )
            return checks
        if ok:
            adb_devices = _parse_adb_devices(out)
        else:
            checks.append(
                DiagnosticCheck(
                    name="android_adb_server",
                    category=CATEGORY,
                    status=Severity.WARN,
                    summary=f"ADB query error: {err.strip() or 'unknown'}",
                    details={"stderr": err.strip()},
                )
            )

    fb_devices: list[str] = []
    if fastboot_bin:
        fb_ok, fb_out, _, _ = _run_tool([fastboot_bin, "devices"], audit)
        if fb_ok:
            fb_devices = [ln.strip() for ln in fb_out.splitlines() if ln.strip()]

    if not adb_devices and not fb_devices:
        checks.append(
            DiagnosticCheck(
                name="android_device_detection",
                category=CATEGORY,
                status=Severity.WARN,
                summary="No Android device detected in ADB or Fastboot.",
                recommendation="Connect USB cable, enable USB Debugging (or check Fastboot/Recovery mode).",
            )
        )
        return checks

    if fb_devices:
        checks.append(
            DiagnosticCheck(
                name="android_fastboot_detection",
                category=CATEGORY,
                status=Severity.WARN,
                summary=f"Device(s) in Fastboot/Bootloader mode: {len(fb_devices)}",
                details={"fastboot_devices": fb_devices},
                recommendation="Bootloader mode active — verify customer intent before touching partitions.",
            )
        )

    for serial, state, extra in adb_devices:
        if state != "device":
            sev = Severity.WARN if state in {"unauthorized", "offline"} else Severity.CRITICAL
            rec = (
                "Accept 'Allow USB debugging' RSA prompt on device screen."
                if state == "unauthorized"
                else f"Device reported state '{state}' — verify cable, recovery state, or boot failure."
            )
            checks.append(
                DiagnosticCheck(
                    name=f"android_state_{serial[:10]}",
                    category=CATEGORY,
                    status=sev,
                    summary=f"{serial} is '{state}' ({extra})".strip(),
                    details={"serial": serial, "state": state, "extra": extra},
                    recommendation=rec,
                )
            )
            continue

        # Read-only properties
        _, model_out, _, _ = _run_tool([adb_bin, "-s", serial, "shell", "getprop", "ro.product.model"], audit, serial)
        _, ver_out, _, _ = _run_tool([adb_bin, "-s", serial, "shell", "getprop", "ro.build.version.release"], audit, serial)
        _, patch_out, _, _ = _run_tool([adb_bin, "-s", serial, "shell", "getprop", "ro.build.version.security_patch"], audit, serial)
        _, vb_out, _, _ = _run_tool([adb_bin, "-s", serial, "shell", "getprop", "ro.boot.verifiedbootstate"], audit, serial)
        _, lock_out, _, _ = _run_tool([adb_bin, "-s", serial, "shell", "getprop", "ro.boot.flash.locked"], audit, serial)

        model = model_out.strip() or "Android Device"
        rel = ver_out.strip() or "?"
        vb = vb_out.strip() or "unknown"
        locked = lock_out.strip() or "unknown"
        vb_status = Severity.WARN if vb not in {"green", "unknown", ""} else Severity.OK

        checks.append(
            DiagnosticCheck(
                name=f"android_identity_{serial[:10]}",
                category=CATEGORY,
                status=vb_status,
                summary=f"{model} | Android {rel} | verifiedboot={vb} | locked={locked}",
                details={
                    "serial": serial,
                    "model": model,
                    "android_release": rel,
                    "security_patch": patch_out.strip(),
                    "verified_boot": vb,
                    "bootloader_locked": locked,
                },
                recommendation="Non-green verified boot state detected (unlocked/modified firmware)." if vb_status == Severity.WARN else None,
            )
        )

        # Battery check
        bat_ok, bat_out, _, _ = _run_tool([adb_bin, "-s", serial, "shell", "dumpsys", "battery"], audit, serial)
        if bat_ok and bat_out.strip():
            bat = _parse_battery(bat_out)
            level = int(bat["level"]) if bat.get("level", "").isdigit() else None
            temp_c = round(int(bat["temperature"]) / 10.0, 1) if bat.get("temperature", "").isdigit() else None
            bat_sev = Severity.OK
            rec = None
            if temp_c is not None and temp_c >= 45.0:
                bat_sev = Severity.CRITICAL
                rec = f"Battery temperature elevated ({temp_c}C): inspect for thermal/charging fault."
            elif level is not None and level <= 15:
                bat_sev = Severity.WARN
                rec = "Battery low (<=15%): connect reliable charger."
            checks.append(
                DiagnosticCheck(
                    name=f"android_battery_{serial[:10]}",
                    category=CATEGORY,
                    status=bat_sev,
                    summary=f"Battery: {level if level is not None else '?'}% | Temp: {temp_c if temp_c is not None else '?'}C | Health code: {bat.get('health', '?')}",
                    details={"level": level, "temp_c": temp_c, "raw": bat},
                    recommendation=rec,
                )
            )

        # /data storage check
        df_ok, df_out, _, _ = _run_tool([adb_bin, "-s", serial, "shell", "df", "-h", "/data"], audit, serial)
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
                    name=f"android_storage_{serial[:10]}",
                    category=CATEGORY,
                    status=df_sev,
                    summary=f"/data usage: {pct}%" if pct is not None else data_line,
                    details={"df_line": data_line, "used_pct": pct},
                    recommendation="Userdata nearly full — back up customer data immediately before updates." if df_sev != Severity.OK else None,
                )
            )

        # Crash buffer dump
        crash_ok, crash_out, _, _ = _run_tool([adb_bin, "-s", serial, "logcat", "-d", "-b", "crash", "-t", "30"], audit, serial)
        if crash_ok:
            fatal_lines = [ln for ln in crash_out.splitlines() if "FATAL EXCEPTION" in ln or "Fatal signal" in ln]
            checks.append(
                DiagnosticCheck(
                    name=f"android_crashlog_{serial[:10]}",
                    category=CATEGORY,
                    status=Severity.WARN if fatal_lines else Severity.OK,
                    summary=f"Crash buffer fatal signatures: {len(fatal_lines)}",
                    details={"fatal_samples": fatal_lines[:8]},
                    recommendation="Review fatal crash samples in details for app/system fault." if fatal_lines else None,
                )
            )

    return checks

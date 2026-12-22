"""Unified parallel triage orchestrator across iOS, macOS, Android, Samsung, PC, PS5, Switch, Quest, Steam, Xbox, and Data Recovery."""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from diagnosis.android.triage import run_android_triage
from diagnosis.apple.triage import run_apple_triage
from diagnosis.core.audit import DEFAULT_LOGS_DIR, AuditLogger
from diagnosis.core.models import AuditEntry, DiagnosticCheck, DiagnosisScope, Severity, TriageReport, utc_now_iso
from diagnosis.core.pipeline import PipelineAdapterPlaceholder, parse_work_order_input
from diagnosis.data_recovery.triage import run_recovery_preflight
from diagnosis.macos.triage import run_macos_triage
from diagnosis.pc.triage import run_pc_triage
from diagnosis.ps4.triage import run_ps4_triage
from diagnosis.ps5.triage import run_ps5_triage
from diagnosis.quest.triage import run_quest_triage
from diagnosis.samsung.triage import run_samsung_triage
from diagnosis.steam.triage import run_steam_triage
from diagnosis.switch.triage import run_switch_triage
from diagnosis.xbox.triage import run_xbox_triage

VALID_TARGETS: tuple[str, ...] = (
    "apple",
    "macos",
    "android",
    "samsung",
    "pc",
    "ps5",
    "ps4",
    "switch",
    "quest",
    "steam",
    "xbox",
    "data_recovery",
)
TARGET_ALIASES: dict[str, str] = {
    "ios": "apple",
    "iphone": "apple",
    "ipad": "apple",
    "mac": "macos",
    "osx": "macos",
    "galaxy": "samsung",
    "knox": "samsung",
    "console": "ps5",
    "playstation": "ps5",
    "ps4pro": "ps4",
    "ps4slim": "ps4",
    "nintendo": "switch",
    "joycon": "switch",
    "quest": "quest",
    "oculus": "quest",
    "occulus": "quest",
    "vr": "quest",
    "valve": "steam",
    "deck": "steam",
    "steamdeck": "steam",
    "steam-deck": "steam",
    "xbox": "xbox",
    "xbox360": "xbox",
    "xboxone": "xbox",
    "xbox-series": "xbox",
    "recovery": "data_recovery",
    "data-recovery": "data_recovery",
    "linux": "pc",
    "windows": "pc",
}


@dataclass(frozen=True)
class TriageOptions:
    """Optional intake and recovery parameters for run_triage."""

    source_path: str | None = None
    dest_path: str | None = None
    expected_id: str | None = None
    diagnosis_scope: DiagnosisScope = "both"
    connection_type: str = "usb"
    ai_choice: str = "ensemble"
    symptom_note: str | None = None


def generate_work_order(prefix: str = "WO") -> str:
    """Generate a compact UTC timestamped work-order identifier."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return f"{prefix}-{stamp}"


def generate_ticket_id(prefix: str = "WO") -> str:
    """Alias for generate_work_order for backwards compatibility."""
    return generate_work_order(prefix=prefix)


def _resolve_targets(targets: list[str] | None) -> list[str]:
    if not targets:
        raise ValueError(
            f"Explicit device platform required ({', '.join(VALID_TARGETS)}). "
            "Full-bench shotgun scans are disabled."
        )
    chosen = [t.lower().strip() for t in targets if t and t.strip()]
    if not chosen or any(t in {"all", "auto"} for t in chosen):
        raise ValueError(
            f"Select an explicit device platform ({', '.join(VALID_TARGETS)}). "
            "Wildcard 'all'/'auto' scans are disabled to avoid wasted compute and noisy logs."
        )
    ordered: list[str] = []
    unknown: list[str] = []
    for item in chosen:
        alias = TARGET_ALIASES.get(item, item)
        if alias in VALID_TARGETS:
            if alias not in ordered:
                ordered.append(alias)
        else:
            unknown.append(item)
    if unknown or not ordered:
        raise ValueError(
            f"Unknown device platform(s): {', '.join(unknown) or 'none'}. "
            f"Valid platforms: {', '.join(VALID_TARGETS)}."
        )
    return ordered


def _merge_options(options: TriageOptions | None, kwargs: dict[str, Any]) -> TriageOptions:
    base = options or TriageOptions()
    return TriageOptions(
        source_path=kwargs.get("source_path", base.source_path),
        dest_path=kwargs.get("dest_path", base.dest_path),
        expected_id=kwargs.get("expected_id", base.expected_id),
        diagnosis_scope=kwargs.get("diagnosis_scope", base.diagnosis_scope),
        connection_type=kwargs.get("connection_type", base.connection_type),
        ai_choice=kwargs.get("ai_choice", base.ai_choice),
        symptom_note=kwargs.get("symptom_note", base.symptom_note),
    )


def _run_target_isolated(target: str, audit: AuditLogger, opts: TriageOptions) -> list[DiagnosticCheck]:
    """Run one platform module with crash isolation — a crash becomes a critical check, never a dead report."""
    dispatch = {
        "apple": lambda: run_apple_triage(audit),
        "macos": lambda: run_macos_triage(audit),
        "android": lambda: run_android_triage(audit),
        "samsung": lambda: run_samsung_triage(audit),
        "pc": lambda: run_pc_triage(audit),
        "ps5": lambda: run_ps5_triage(audit),
        "ps4": lambda: run_ps4_triage(audit),
        "switch": lambda: run_switch_triage(audit),
        "quest": lambda: run_quest_triage(audit),
        "steam": lambda: run_steam_triage(audit),
        "xbox": lambda: run_xbox_triage(audit),
        "data_recovery": lambda: run_recovery_preflight(
            audit,
            source_path=opts.source_path,
            dest_path=opts.dest_path,
            expected_id=opts.expected_id,
        ),
    }
    runner_fn = dispatch.get(target)
    if runner_fn is None:
        return []
    try:
        return runner_fn()
    except Exception as exc:
        return [
            DiagnosticCheck(
                name=f"{target} platform module",
                category=target,
                check_type="hardware",
                status=Severity.CRITICAL,
                summary=f"Platform triage module crashed: {type(exc).__name__}: {exc}",
                recommendation="Re-run this platform individually; inspect logs/ for the failing command.",
            )
        ]


_SYMPTOM_RULES: tuple[tuple[str, tuple[str, ...], str, Severity], ...] = (
    (
        "liquid_damage",
        ("liquid", "water", "spill", "corrosion", "wet"),
        "Liquid damage reported — verify board is completely dry before powering on; route to HITL board/ultrasonic inspection.",
        Severity.WARN,
    ),
    (
        "battery_charging",
        ("charge", "charging", "battery", "drain", "power"),
        "Power/charging issue reported — prioritize battery telemetry, USB-C/Lightning draw, and power rail checks.",
        Severity.OK,
    ),
    (
        "display_hdmi",
        ("display", "hdmi", "screen", "black screen", "no video"),
        "Display/HDMI issue reported — verify USB/bus boot alive state first to isolate display/HDMI IC vs. board fault.",
        Severity.OK,
    ),
    (
        "thermal_fan",
        ("overheat", "fan", "hot", "thermal", "shutdown"),
        "Thermal/fan issue reported — prioritize temperature sensors, heatsink airflow, and paste/liquid-metal inspection.",
        Severity.OK,
    ),
    (
        "boot_loop_crash",
        ("boot", "crash", "logo", "freeze", "hang", "safe mode"),
        "Boot/crash issue reported — prioritize OS version, /data storage fullness, verified boot/Knox, and crash logs.",
        Severity.OK,
    ),
    (
        "storage_recovery",
        ("drive", "clicking", "recovery", "not detected", "ssd", "hdd"),
        "Storage/data-recovery issue reported — enforce read-only inspection, I/O HALT checks, and >=1.5x isolated clone target.",
        Severity.OK,
    ),
)


def _symptom_focus_check(ordered_targets: list[str], symptom_clean: str | None) -> DiagnosticCheck | None:
    if not symptom_clean:
        return None
    low = symptom_clean.lower()
    primary = ordered_targets[0]
    for focus_id, keywords, guidance, sev in _SYMPTOM_RULES:
        if any(kw in low for kw in keywords):
            return DiagnosticCheck(
                name=f"{primary}_symptom_focus",
                category=primary,
                check_type="safety" if sev != Severity.OK else "software",
                status=sev,
                summary=f"Client-reported focus ({focus_id}): {symptom_clean}",
                details={"focus": focus_id, "playbook": f"diagnosis/{primary}/AGENT.md"},
                recommendation=guidance,
            )
    return None


def _execute_targets(ordered_targets: list[str], audit: AuditLogger, opts: TriageOptions) -> list[DiagnosticCheck]:
    if len(ordered_targets) == 1:
        return _run_target_isolated(ordered_targets[0], audit, opts)
    checks: list[DiagnosticCheck] = []
    with ThreadPoolExecutor(max_workers=len(ordered_targets)) as pool:
        futures = [pool.submit(_run_target_isolated, target, audit, opts) for target in ordered_targets]
        for fut in futures:
            checks.extend(fut.result())
    return checks


def _persist_to_db(report: TriageReport, audit: AuditLogger, effective_logs_dir: Path) -> None:
    try:
        from diagnosis.db.store import get_db

        get_db(effective_logs_dir).save_triage_report(report)
    except Exception as exc:
        audit.record(
            AuditEntry(
                ticket_id=audit.ticket_id,
                category="pipeline",
                action="db_save_failed",
                note=f"PostgreSQL save failed ({type(exc).__name__}: {exc}); JSONL audit + report file remain authoritative.",
            )
        )


def run_triage(
    targets: list[str] | None = None,
    work_order: str | None = None,
    ticket_id: str | None = None,
    qr_payload: str | None = None,
    logs_dir: Path | None = None,
    options: TriageOptions | None = None,
    **kwargs: Any,
) -> TriageReport:
    """Run selected read-only triage modules in parallel for a work order and persist audit log + report."""
    t0 = time.perf_counter()
    ordered_targets = _resolve_targets(targets)
    opts = _merge_options(options, kwargs)

    raw_input = (qr_payload or work_order or ticket_id or "").strip()
    if not raw_input:
        raise ValueError("A work order number or QR code scan is required before starting diagnosis.")

    resolved_wo, parsed_qr = parse_work_order_input(raw_input)
    final_qr = qr_payload.strip() if qr_payload and qr_payload.strip() else parsed_qr
    pipeline_ref = PipelineAdapterPlaceholder().lookup_work_order(resolved_wo, qr_payload=final_qr)
    effective_logs_dir = logs_dir if logs_dir is not None else DEFAULT_LOGS_DIR
    scope_clean: DiagnosisScope = opts.diagnosis_scope if opts.diagnosis_scope in ("both", "hardware", "software") else "both"
    conn_clean = (opts.connection_type or "usb").strip() or "usb"
    ai_clean = (opts.ai_choice or "ensemble").strip() or "ensemble"
    symptom_clean = opts.symptom_note.strip() if opts.symptom_note and opts.symptom_note.strip() else None

    audit = AuditLogger(ticket_id=resolved_wo, logs_dir=effective_logs_dir)
    audit.record(
        AuditEntry(
            ticket_id=audit.ticket_id,
            category="intake",
            action="intake_config",
            note=f"scope={scope_clean} connection={conn_clean} ai={ai_clean} targets={','.join(ordered_targets)}"
            + (f" symptom={symptom_clean}" if symptom_clean else ""),
        )
    )
    report = TriageReport(
        work_order=resolved_wo,
        ticket_id=audit.ticket_id,
        qr_payload=final_qr,
        pipeline_status=pipeline_ref.pipeline_status,
        categories=ordered_targets,
        diagnosis_scope=scope_clean,
        connection_type=conn_clean,
        ai_choice=ai_clean,
        symptom_note=symptom_clean,
        audit_log_path=str(audit.log_path),
    )

    checks = _execute_targets(ordered_targets, audit, opts)
    focus_chk = _symptom_focus_check(ordered_targets, symptom_clean)
    if focus_chk is not None:
        checks = [focus_chk, *checks]
    if scope_clean in ("hardware", "software"):
        checks = [
            chk
            for chk in checks
            if chk.check_type == scope_clean or chk.check_type == "safety" or chk.status == Severity.HALT
        ]
    report.checks = checks

    report.duration_ms = max(1, int((time.perf_counter() - t0) * 1000))
    report.finished_at = utc_now_iso()
    report.recompute_status()
    report.estimated_time_to_fix = estimate_time_to_fix(report)
    audit.save_report(report)
    _persist_to_db(report, audit, effective_logs_dir)
    return report


def estimate_time_to_fix(report: TriageReport) -> str:
    """Compute a fast initial timeline estimate — no corrections performed until customer approves ETA."""
    if report.halt_reasons or report.overall_status.value == "halt":
        return "24–72 hrs (HALT triggered: hardware/data-recovery bench evaluation & customer approval required)"
    flagged = [c for c in report.checks if c.status.value in {"warn", "critical"}]
    if not flagged:
        return "15–30 min (No critical hardware/software faults detected; confirm customer symptom before quoting)"
    has_hw_crit = any(c.check_type == "hardware" and c.status.value == "critical" for c in flagged)
    has_hw_warn = any(c.check_type == "hardware" for c in flagged)
    has_sw_crit = any(c.check_type == "software" and c.status.value == "critical" for c in flagged)
    if has_hw_crit:
        return "2–4 hrs (Critical hardware fault detected — confirm part stock & customer ETA approval first)"
    if has_hw_warn and has_sw_crit:
        return "1–3 hrs (Hardware + critical software issue — backup & customer timeline approval required)"
    if has_hw_warn:
        return "1–2 hrs (Hardware inspection / component replacement — provide quote & timeline before repair)"
    if has_sw_crit:
        return "45–90 min (Critical software/storage issue — verify backup & timeline before corrections)"
    return "30–60 min (Standard software/config triage — provide timeline before any corrections)"

"""Unified parallel triage orchestrator across iOS, macOS, Android, Samsung, PC, PS5, Switch, Quest, Steam, Xbox, and Data Recovery."""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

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

VALID_TARGETS: tuple[str, ...] = ("apple", "macos", "android", "samsung", "pc", "ps5", "ps4", "switch", "quest", "steam", "xbox", "data_recovery")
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


def generate_work_order(prefix: str = "WO") -> str:
    """Generate a compact UTC timestamped work-order identifier."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return f"{prefix}-{stamp}"


def generate_ticket_id(prefix: str = "WO") -> str:
    """Alias for generate_work_order for backwards compatibility."""
    return generate_work_order(prefix=prefix)


def run_triage(
    targets: list[str] | None = None,
    work_order: str | None = None,
    ticket_id: str | None = None,
    qr_payload: str | None = None,
    source_path: str | None = None,
    dest_path: str | None = None,
    expected_id: str | None = None,
    diagnosis_scope: DiagnosisScope = "both",
    connection_type: str = "usb",
    ai_choice: str = "ensemble",
    symptom_note: str | None = None,
    logs_dir: Path | None = None,
) -> TriageReport:
    """Run selected read-only triage modules in parallel for a work order and persist audit log + report."""
    t0 = time.perf_counter()
    chosen = [t.lower().strip() for t in (targets or list(VALID_TARGETS))]
    if "all" in chosen or "auto" in chosen:
        chosen = list(VALID_TARGETS)

    ordered_targets: list[str] = []
    for item in chosen:
        alias = TARGET_ALIASES.get(item, item)
        if alias in VALID_TARGETS and alias not in ordered_targets:
            ordered_targets.append(alias)
    if not ordered_targets:
        ordered_targets = list(VALID_TARGETS)

    raw_input = (qr_payload or work_order or ticket_id or "").strip()
    if not raw_input:
        raise ValueError("A work order number or QR code scan is required before starting diagnosis.")

    resolved_wo, parsed_qr = parse_work_order_input(raw_input)
    final_qr = qr_payload.strip() if qr_payload and qr_payload.strip() else parsed_qr
    pipeline_ref = PipelineAdapterPlaceholder().lookup_work_order(resolved_wo, qr_payload=final_qr)
    effective_logs_dir = logs_dir if logs_dir is not None else DEFAULT_LOGS_DIR
    scope_clean: DiagnosisScope = diagnosis_scope if diagnosis_scope in ("both", "hardware", "software") else "both"
    conn_clean = (connection_type or "usb").strip() or "usb"
    ai_clean = (ai_choice or "ensemble").strip() or "ensemble"
    symptom_clean = symptom_note.strip() if symptom_note and symptom_note.strip() else None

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

    def _run_one(target: str) -> list[DiagnosticCheck]:
        if target == "apple":
            return run_apple_triage(audit)
        if target == "macos":
            return run_macos_triage(audit)
        if target == "android":
            return run_android_triage(audit)
        if target == "samsung":
            return run_samsung_triage(audit)
        if target == "pc":
            return run_pc_triage(audit)
        if target == "ps5":
            return run_ps5_triage(audit)
        if target == "ps4":
            return run_ps4_triage(audit)
        if target == "switch":
            return run_switch_triage(audit)
        if target == "quest":
            return run_quest_triage(audit)
        if target == "steam":
            return run_steam_triage(audit)
        if target == "xbox":
            return run_xbox_triage(audit)
        if target == "data_recovery":
            return run_recovery_preflight(
                audit,
                source_path=source_path,
                dest_path=dest_path,
                expected_id=expected_id,
            )
        return []

    def _run_one_isolated(target: str) -> list[DiagnosticCheck]:
        """Platform isolation — one crashed module becomes a critical check, never a dead report."""
        try:
            return _run_one(target)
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

    if len(ordered_targets) == 1:
        report.checks.extend(_run_one_isolated(ordered_targets[0]))
    else:
        with ThreadPoolExecutor(max_workers=len(ordered_targets)) as pool:
            futures = [(target, pool.submit(_run_one_isolated, target)) for target in ordered_targets]
            for _, fut in futures:
                report.checks.extend(fut.result())

    if scope_clean in ("hardware", "software"):
        report.checks = [
            chk
            for chk in report.checks
            if chk.check_type == scope_clean or chk.check_type == "safety" or chk.status == Severity.HALT
        ]

    report.duration_ms = max(1, int((time.perf_counter() - t0) * 1000))
    report.finished_at = utc_now_iso()
    report.recompute_status()
    report.estimated_time_to_fix = estimate_time_to_fix(report)
    audit.save_report(report)
    try:
        from diagnosis.db.store import get_db

        get_db(effective_logs_dir).save_triage_report(report)
    except Exception as exc:
        audit.record(
            AuditEntry(
                ticket_id=audit.ticket_id,
                category="pipeline",
                action="db_save_failed",
                note=f"SQLite save failed ({type(exc).__name__}: {exc}); JSONL audit + report file remain authoritative.",
            )
        )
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

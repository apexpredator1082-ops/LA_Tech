"""Unified triage orchestrator across Apple, Android, PC, and Data Recovery."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from diagnosis.android.triage import run_android_triage
from diagnosis.apple.triage import run_apple_triage
from diagnosis.core.audit import DEFAULT_LOGS_DIR, AuditLogger
from diagnosis.core.models import TriageReport, utc_now_iso
from diagnosis.core.pipeline import PipelineAdapterPlaceholder, parse_work_order_input
from diagnosis.data_recovery.triage import run_recovery_preflight
from diagnosis.pc.triage import run_pc_triage

VALID_TARGETS: tuple[str, ...] = ("apple", "android", "pc", "data_recovery")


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
    logs_dir: Path = DEFAULT_LOGS_DIR,
) -> TriageReport:
    """Run selected read-only triage modules for a work order and persist audit log + report."""
    chosen = [t.lower() for t in (targets or list(VALID_TARGETS))]
    if "all" in chosen or "auto" in chosen:
        chosen = list(VALID_TARGETS)
    # Deduplicate while preserving order
    ordered_targets: list[str] = []
    for item in chosen:
        alias = "data_recovery" if item in {"recovery", "data-recovery"} else item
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
    audit = AuditLogger(ticket_id=resolved_wo, logs_dir=logs_dir)
    report = TriageReport(
        work_order=resolved_wo,
        ticket_id=audit.ticket_id,
        qr_payload=final_qr,
        pipeline_status=pipeline_ref.pipeline_status,
        categories=ordered_targets,
        audit_log_path=str(audit.log_path),
    )

    for target in ordered_targets:
        if target == "apple":
            report.checks.extend(run_apple_triage(audit))
        elif target == "android":
            report.checks.extend(run_android_triage(audit))
        elif target == "pc":
            report.checks.extend(run_pc_triage(audit))
        elif target == "data_recovery":
            report.checks.extend(
                run_recovery_preflight(
                    audit,
                    source_path=source_path,
                    dest_path=dest_path,
                    expected_id=expected_id,
                )
            )

    report.finished_at = utc_now_iso()
    report.recompute_status()
    audit.save_report(report)
    return report

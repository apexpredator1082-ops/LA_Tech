"""Work-order / QR-code intake parser, session resolver, and company pipeline contract."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from pydantic import BaseModel, Field

from diagnosis.core.audit import DEFAULT_LOGS_DIR, read_audit_entries, read_saved_report, sanitize_ticket_id
from diagnosis.core.models import Severity, TriageReport

_KV_WO_RE = re.compile(r"^(?:wo|work_order|workorder|ticket)\s*[:=]\s*(.+)$", re.IGNORECASE)


class WorkOrderRef(BaseModel):
    """Shop work-order reference linked to an intake triage session."""

    work_order: str
    qr_payload: str | None = None
    pipeline_connected: bool = False
    pipeline_provider: str = "placeholder"
    pipeline_status: str = "pending_integration"
    fetched_at_utc: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class WorkOrderSession(WorkOrderRef):
    """Resolved local work-order session including any prior intake history."""

    ticket_id: str
    has_existing_report: bool = False
    audit_entry_count: int = 0
    last_overall_status: str | None = None
    last_run_at: str | None = None
    existing_report: dict[str, Any] | None = None


class PipelinePayload(BaseModel):
    """Standardized diagnosis payload ready to copy or push to the company pipeline."""

    work_order: str
    ticket_id: str
    overall_status: str
    repair_gate_status: str = "DIAGNOSIS_ONLY_NO_CORRECTIONS_UNTIL_TIMELINE_APPROVED"
    estimated_time_to_fix: str = "Pending diagnosis review"
    diagnosis_scope: str = "both"
    connection_type: str = "usb"
    ai_choice: str = "ensemble"
    symptom_note: str | None = None
    categories: list[str]
    duration_ms: int
    hardware_findings: list[str] = Field(default_factory=list)
    software_findings: list[str] = Field(default_factory=list)
    safety_findings: list[str] = Field(default_factory=list)
    recommendations: list[str] = Field(default_factory=list)
    halt_reasons: list[str] = Field(default_factory=list)
    tech_notes: str
    audit_log_path: str
    report_path: str | None = None
    generated_at_utc: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


def parse_work_order_input(raw_input: str) -> tuple[str, str | None]:
    """Extract a canonical work-order number from a plain string or scanned QR payload.

    Supports plain work orders (`WO-1042`, `1042`), JSON QR payloads (`{"work_order": "WO-1042"}`),
    URL QR codes (`https://.../wo/WO-1042` or `?wo=WO-1042`), and `WO:1042` prefixes.
    Returns `(work_order, qr_payload_if_structured)`.
    """
    text = raw_input.strip()
    if not text:
        raise ValueError("Work order number or QR scan payload cannot be empty.")

    # 1. JSON QR payload
    if text.startswith("{") and text.endswith("}"):
        try:
            data = json.loads(text)
            if isinstance(data, dict):
                for key in ("work_order", "workOrder", "wo", "ticket", "ticket_id", "id"):
                    val = data.get(key)
                    if val is not None and str(val).strip():
                        return (str(val).strip(), text)
        except json.JSONDecodeError:
            pass

    # 2. URL QR payload
    if text.startswith(("http://", "https://")):
        parsed = urlparse(text)
        qs = parse_qs(parsed.query)
        for key in ("work_order", "wo", "ticket", "id"):
            vals = qs.get(key)
            if vals and vals[0].strip():
                return (vals[0].strip(), text)
        segments = [seg.strip() for seg in parsed.path.split("/") if seg.strip()]
        if segments:
            return (segments[-1], text)

    # 3. Key-value prefix (e.g. "WO:1042" or "WORK_ORDER=WO-1042")
    match = _KV_WO_RE.match(text)
    if match:
        extracted = match.group(1).strip()
        if extracted:
            return (extracted, text)

    return (text, None)


def resolve_work_order_session(
    raw_input: str,
    logs_dir: Path = DEFAULT_LOGS_DIR,
    adapter: PipelineAdapterPlaceholder | None = None,
) -> WorkOrderSession:
    """Parse a work-order input and inspect local history + pipeline adapter.

    `adapter` lets a wired company-pipeline connector be injected without editing
    the resolver; defaults to the local placeholder (no external network I/O).
    """
    wo, qr_payload = parse_work_order_input(raw_input)
    ticket_id = sanitize_ticket_id(wo)
    ref = (adapter or PipelineAdapterPlaceholder()).lookup_work_order(wo, qr_payload=qr_payload)
    prior_report = read_saved_report(ticket_id, logs_dir=logs_dir)
    audit_entries = read_audit_entries(ticket_id, logs_dir=logs_dir)

    return WorkOrderSession(
        **ref.model_dump(),
        ticket_id=ticket_id,
        has_existing_report=prior_report is not None,
        audit_entry_count=len(audit_entries),
        last_overall_status=prior_report.overall_status.value if prior_report else None,
        last_run_at=prior_report.finished_at if prior_report else None,
        existing_report=prior_report.model_dump() if prior_report else None,
    )


def build_pipeline_payload(report: TriageReport) -> PipelinePayload:
    """Build a structured company-pipeline payload and formatted tech note from a report."""
    hw: list[str] = []
    sw: list[str] = []
    sf: list[str] = []
    recs: list[str] = []

    for chk in report.checks:
        line = f"[{chk.status.value.upper()}] ({chk.category}) {chk.name}: {chk.summary}"
        if chk.check_type == "software":
            sw.append(line)
        elif chk.check_type == "safety":
            sf.append(line)
        else:
            hw.append(line)
        if chk.recommendation:
            recs.append(f"- ({chk.category}) {chk.recommendation}")

    note_lines = [
        f"LA TECH DIAGNOSTIC SUMMARY — WO: {report.work_order}",
        f"Status: {report.overall_status.value.upper()} | Platforms: {', '.join(report.categories)} | Time: {report.duration_ms}ms",
        f"Focus: {report.diagnosis_scope.upper()} | Connection: {report.connection_type} | AI: {report.ai_choice}",
        f"Reported Issue (Looking For): {report.symptom_note or 'Not specified'}",
        f"Repair Gate: {report.repair_gate_status}",
        f"Estimated Time to Fix: {report.estimated_time_to_fix}",
    ]
    if report.halt_reasons:
        note_lines.append("HALT TRIGGERS:")
        note_lines.extend(f"  ! {r}" for r in report.halt_reasons)
    if hw:
        note_lines.append("HARDWARE CHECKS:")
        note_lines.extend(f"  {item}" for item in hw)
    if sw:
        note_lines.append("SOFTWARE CHECKS:")
        note_lines.extend(f"  {item}" for item in sw)
    if sf:
        note_lines.append("SAFETY / RECOVERY CHECKS:")
        note_lines.extend(f"  {item}" for item in sf)
    if recs:
        note_lines.append("RECOMMENDED NEXT STEPS:")
        note_lines.extend(f"  {r}" for r in recs)
    note_lines.append(f"Audit Trail: {report.audit_log_path}")

    return PipelinePayload(
        work_order=report.work_order,
        ticket_id=report.ticket_id,
        overall_status=report.overall_status.value if isinstance(report.overall_status, Severity) else str(report.overall_status),
        repair_gate_status=report.repair_gate_status,
        estimated_time_to_fix=report.estimated_time_to_fix,
        diagnosis_scope=report.diagnosis_scope,
        connection_type=report.connection_type,
        ai_choice=report.ai_choice,
        symptom_note=report.symptom_note,
        categories=list(report.categories),
        duration_ms=report.duration_ms,
        hardware_findings=hw,
        software_findings=sw,
        safety_findings=sf,
        recommendations=recs,
        halt_reasons=list(report.halt_reasons),
        tech_notes="\n".join(note_lines),
        audit_log_path=report.audit_log_path,
        report_path=report.report_path,
    )


class PipelineAdapterPlaceholder:
    """Stub adapter for future shop ticketing / company pipeline API integration."""

    provider_name = "placeholder"

    def lookup_work_order(self, work_order: str, qr_payload: str | None = None) -> WorkOrderRef:
        """Return a local placeholder work-order reference without external network I/O."""
        return WorkOrderRef(
            work_order=work_order,
            qr_payload=qr_payload,
            pipeline_connected=False,
            pipeline_provider=self.provider_name,
            pipeline_status="local_intake_only (pipeline integration pending)",
        )

    def sync_report_stub(self, work_order: str, report_path: str, payload: PipelinePayload | None = None) -> dict[str, object]:
        """Placeholder hook for pushing a finished triage report to the company pipeline."""
        return {
            "work_order": work_order,
            "synced": False,
            "provider": self.provider_name,
            "report_path": report_path,
            "note": "External company pipeline connector not yet configured — use Copy Tech Notes or wire adapter in diagnosis/core/pipeline.py.",
            "payload": payload.model_dump() if payload else None,
        }

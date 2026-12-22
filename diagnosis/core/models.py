"""Pydantic models for triage checks, audit logs, and intake reports."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field


class Severity(str, Enum):
    """Severity level for an individual diagnostic check or overall report."""

    OK = "ok"
    WARN = "warn"
    CRITICAL = "critical"
    HALT = "halt"
    UNKNOWN = "unknown"


CheckType = Literal["hardware", "software", "safety"]
DiagnosisScope = Literal["both", "hardware", "software"]


SEVERITY_RANK: dict[Severity, int] = {
    Severity.OK: 0,
    Severity.UNKNOWN: 1,
    Severity.WARN: 2,
    Severity.CRITICAL: 3,
    Severity.HALT: 4,
}


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


class DiagnosticCheck(BaseModel):
    """Single read-only diagnostic check result."""

    name: str
    category: str
    check_type: CheckType = "hardware"
    status: Severity
    summary: str
    details: dict[str, Any] = Field(default_factory=dict)
    recommendation: str | None = None


class AuditEntry(BaseModel):
    """Immutable audit record for a command execution, path access, or checksum."""

    timestamp_utc: str = Field(default_factory=utc_now_iso)
    ticket_id: str
    work_order: str | None = None
    category: str
    action: str
    command: list[str] | None = None
    target_path: str | None = None
    exit_code: int | None = None
    sha256: str | None = None
    blocked: bool = False
    note: str | None = None


class TriageReport(BaseModel):
    """Aggregated diagnostic intake report for a customer work order."""

    work_order: str
    ticket_id: str
    qr_payload: str | None = None
    pipeline_status: str = "local_intake_only (pipeline integration pending)"
    categories: list[str]
    diagnosis_scope: DiagnosisScope = "both"
    connection_type: str = "usb"
    ai_choice: str = "ensemble"
    symptom_note: str | None = None
    started_at: str = Field(default_factory=utc_now_iso)
    finished_at: str = Field(default_factory=utc_now_iso)
    duration_ms: int = 0
    overall_status: Severity = Severity.OK
    checks: list[DiagnosticCheck] = Field(default_factory=list)
    halt_reasons: list[str] = Field(default_factory=list)
    repair_gate_status: str = "DIAGNOSIS_ONLY_NO_CORRECTIONS_UNTIL_TIMELINE_APPROVED"
    estimated_time_to_fix: str = "Pending diagnosis review"
    audit_log_path: str
    report_path: str | None = None

    def recompute_status(self) -> None:
        """Compute overall_status and collect halt_reasons from checks (idempotent)."""
        if self.overall_status == Severity.HALT and self.halt_reasons:
            return  # already computed — re-running would duplicate halt reasons
        if self.halt_reasons:
            self.overall_status = Severity.HALT
            return
        worst = Severity.OK
        for chk in self.checks:
            if chk.status == Severity.HALT:
                self.halt_reasons.append(f"{chk.name}: {chk.summary}")
            if SEVERITY_RANK[chk.status] > SEVERITY_RANK[worst]:
                worst = chk.status
        self.overall_status = worst

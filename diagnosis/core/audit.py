"""Append-only timestamped audit logging for LA Tech diagnostics."""

from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path

from diagnosis.core.config import DIAGNOSIS_ROOT, REPO_ROOT, load_dotenv_file
from diagnosis.core.models import AuditEntry, TriageReport

load_dotenv_file()
DEFAULT_LOGS_DIR = Path(os.environ.get("LA_TECH_LOGS_DIR", "").strip() or str(DIAGNOSIS_ROOT / "logs"))
_SAFE_TICKET_RE = re.compile(r"[^A-Za-z0-9._-]+")

__all__ = [
    "AuditLogger",
    "DEFAULT_LOGS_DIR",
    "REPO_ROOT",
    "list_recent_tickets",
    "read_audit_entries",
    "read_saved_report",
    "sanitize_ticket_id",
]


def sanitize_ticket_id(ticket_id: str) -> str:
    """Normalize ticket_id into a safe filename stem."""
    cleaned = _SAFE_TICKET_RE.sub("-", ticket_id.strip()).strip("-")
    return cleaned or "intake-session"


class AuditLogger:
    """Thread-safe append-only JSONL audit logger backed by fsync for durability."""

    def __init__(self, ticket_id: str, logs_dir: Path = DEFAULT_LOGS_DIR) -> None:
        self.ticket_id = sanitize_ticket_id(ticket_id)
        self.logs_dir = Path(logs_dir)
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        self.log_path = self.logs_dir / f"{self.ticket_id}.audit.jsonl"
        self.report_path = self.logs_dir / f"{self.ticket_id}.report.json"
        self._lock = threading.Lock()

    def record(self, entry: AuditEntry) -> None:
        """Append a single audit entry atomically and flush to disk."""
        if entry.work_order is None:
            entry.work_order = self.ticket_id
        payload = entry.model_dump_json()
        with self._lock:
            with open(self.log_path, "a", encoding="utf-8") as fh:
                fh.write(payload + "\n")
                fh.flush()
                os.fsync(fh.fileno())

    def save_report(self, report: TriageReport) -> Path:
        """Persist the latest intake report JSON snapshot."""
        report.report_path = str(self.report_path)
        with self._lock:
            self.report_path.write_text(report.model_dump_json(indent=2) + "\n", encoding="utf-8")
        return self.report_path


def list_recent_tickets(logs_dir: Path = DEFAULT_LOGS_DIR, limit: int = 20) -> list[dict[str, str]]:
    """Return recent work-order report summaries ordered newest first."""
    if not logs_dir.exists():
        return []
    reports = sorted(logs_dir.glob("*.report.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    results: list[dict[str, str]] = []
    for path in reports[:limit]:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            wo = data.get("work_order") or data.get("ticket_id", path.stem)
            results.append(
                {
                    "work_order": wo,
                    "ticket_id": data.get("ticket_id", wo),
                    "overall_status": data.get("overall_status", "unknown"),
                    "started_at": data.get("started_at", ""),
                    "categories": ", ".join(data.get("categories", [])),
                    "report_path": str(path),
                }
            )
        except (OSError, json.JSONDecodeError):
            continue
    return results


def read_audit_entries(ticket_id: str, logs_dir: Path = DEFAULT_LOGS_DIR) -> list[AuditEntry]:
    """Read all recorded audit entries for a ticket."""
    path = Path(logs_dir) / f"{sanitize_ticket_id(ticket_id)}.audit.jsonl"
    if not path.exists():
        return []
    entries: list[AuditEntry] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            entries.append(AuditEntry.model_validate_json(line))
        except (ValueError, json.JSONDecodeError):
            continue  # corrupt/partial line — skip rather than poison the whole trail
    return entries


def read_saved_report(ticket_id: str, logs_dir: Path = DEFAULT_LOGS_DIR) -> TriageReport | None:
    """Read a previously persisted TriageReport for a ticket, if present."""
    path = Path(logs_dir) / f"{sanitize_ticket_id(ticket_id)}.report.json"
    if not path.exists():
        return None
    try:
        return TriageReport.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None

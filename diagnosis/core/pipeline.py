"""Work-order / QR-code intake parser and external pipeline integration placeholder."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse

from pydantic import BaseModel, Field

_KV_WO_RE = re.compile(r"^(?:wo|work_order|workorder|ticket)\s*[:=]\s*(.+)$", re.IGNORECASE)


class WorkOrderRef(BaseModel):
    """Shop work-order reference linked to an intake triage session."""

    work_order: str
    qr_payload: str | None = None
    pipeline_connected: bool = False
    pipeline_provider: str = "placeholder"
    pipeline_status: str = "pending_integration"
    fetched_at_utc: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


def parse_work_order_input(raw_input: str) -> tuple[str, str | None]:
    """Extract a canonical work-order number from a plain string or scanned QR payload.

    Supports plain work orders (`WO-1042`), JSON QR payloads (`{"work_order": "WO-1042"}`),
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


class PipelineAdapterPlaceholder:
    """Stub adapter for future shop ticketing / pipeline API integration."""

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

    def sync_report_stub(self, work_order: str, report_path: str) -> dict[str, object]:
        """Placeholder hook for pushing a finished triage report to an external pipeline."""
        return {
            "work_order": work_order,
            "synced": False,
            "provider": self.provider_name,
            "report_path": report_path,
            "note": "External pipeline connector not yet configured.",
        }

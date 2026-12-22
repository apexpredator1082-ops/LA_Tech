"""Optional on-demand Ollama AI triage synthesizer (supports Ollama Cloud + local Ollama)."""

from __future__ import annotations

import json
from typing import Any

import httpx

from diagnosis.core.config import Settings, get_settings
from diagnosis.core.models import TriageReport

SYSTEM_PROMPT = (
    "You are an expert LA Tech bench repair & data-recovery triage assistant. "
    "WORKFLOW RULE: Diagnose as fast as possible — NO corrections or repairs are performed until a timeline / estimated time to fix is given and approved. "
    "Analyze the read-only diagnostic report and return a concise, actionable technician brief with:\n"
    "1. Hardware vs. Software Assessment (1-2 bullets)\n"
    "2. Most Likely Root Cause (1 bullet)\n"
    "3. Estimated Time to Fix / Customer Timeline (1 bullet)\n"
    "4. Suggested Replacement Part or Manual Query (if applicable)\n"
    "Never suggest performing corrections or destructive actions before timeline approval and backup."
)


def synthesize_triage_with_ollama(
    report: TriageReport,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Send a compact TriageReport summary to Ollama and return the synthesized technician brief."""
    cfg = settings or get_settings()
    compact_checks = [
        {
            "category": c.category,
            "type": c.check_type,
            "name": c.name,
            "status": c.status.value,
            "summary": c.summary,
            "recommendation": c.recommendation,
        }
        for c in report.checks
    ]
    user_content = json.dumps(
        {
            "work_order": report.work_order,
            "overall_status": report.overall_status.value,
            "categories": report.categories,
            "halt_reasons": report.halt_reasons,
            "checks": compact_checks,
        },
        indent=2,
    )

    headers = {"Content-Type": "application/json"}
    if cfg.ollama_api_key:
        headers["Authorization"] = f"Bearer {cfg.ollama_api_key}"

    url = f"{cfg.ollama_base_url.rstrip('/')}/api/chat"
    body = {
        "model": cfg.ollama_model,
        "stream": False,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f"Diagnose this intake report:\n{user_content}"},
        ],
    }

    with httpx.Client(timeout=cfg.ollama_timeout_seconds) as client:
        resp = client.post(url, headers=headers, json=body)
        resp.raise_for_status()
        data = resp.json()

    message = data.get("message", {}) if isinstance(data, dict) else {}
    summary_text = (message.get("content") or data.get("response") or "").strip()
    return {
        "work_order": report.work_order,
        "model": cfg.ollama_model,
        "provider_url": cfg.ollama_base_url,
        "summary": summary_text or "No summary returned by Ollama.",
    }

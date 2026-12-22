"""FastAPI Web UI and JSON API for LA Tech / PS5Guys rapid read-only diagnostics."""

from __future__ import annotations

import shutil
from typing import Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, Field

from diagnosis.core.ai_triage import synthesize_triage_ensemble, synthesize_triage_with_ollama
from diagnosis.core.audit import DEFAULT_LOGS_DIR, list_recent_tickets, read_audit_entries, read_saved_report
from diagnosis.core.config import get_settings
from diagnosis.core.manuals import (
    extract_manual_suggestions,
    fetch_ifixit_guide,
    resolve_local_manual_path,
    search_hardware_manuals,
)
from diagnosis.core.models import TriageReport
from diagnosis.core.pipeline import (
    PipelineAdapterPlaceholder,
    WorkOrderSession,
    build_pipeline_payload,
    resolve_work_order_session,
)
from diagnosis.core.runner import run_triage
from diagnosis.ui.servers import build_placeholder_router

app = FastAPI(
    title="LA Tech — Rapid Intake & Hardware/Software Diagnosis Console",
    description="Read-only iOS, macOS, Android, PC, PS5, and Data Recovery bench console.",
    version="0.2.0",
)
app.include_router(build_placeholder_router())


class WorkOrderResolveRequest(BaseModel):
    """Raw work-order number or scanned QR payload to lock into the active bench session."""

    input: str = Field(..., description="Work order number or QR payload")


class TriageRequest(BaseModel):
    """Payload to trigger a read-only triage run from the Web UI."""

    targets: list[str] = Field(default_factory=lambda: ["all"])
    work_order: Optional[str] = None
    qr_payload: Optional[str] = None
    ticket_id: Optional[str] = None
    source_path: Optional[str] = None
    dest_path: Optional[str] = None
    expected_id: Optional[str] = None
    diagnosis_scope: str = "both"
    connection_type: str = "usb"
    ai_choice: str = "ensemble"


@app.get("/api/health")
def api_health() -> dict[str, object]:
    """Return service health, Ollama configuration readiness (never exposing keys), and CLI tool readiness."""
    settings = get_settings()
    tools = {
        name: bool(shutil.which(name))
        for name in (
            "idevice_id",
            "ideviceinfo",
            "adb",
            "fastboot",
            "lsblk",
            "lsusb",
            "smartctl",
            "ddrescue",
            "sha256sum",
            "agy",
            "ollama",
        )
    }
    return {
        "status": "ok",
        "mode": "read_only",
        "ollama": {
            "configured": settings.ollama_configured,
            "has_api_key": bool(settings.ollama_api_key),
            "model": settings.ollama_model,
            "base_url": settings.ollama_base_url,
        },
        "tools": tools,
    }


@app.get("/api/pipeline")
def api_pipeline_status() -> dict[str, object]:
    """Placeholder endpoint for external company work-order pipeline status."""
    adapter = PipelineAdapterPlaceholder()
    return {
        "connected": False,
        "provider": adapter.provider_name,
        "status": "pending_integration",
        "note": "Work orders are stored locally; use Copy Tech Notes or wire the company pipeline connector in diagnosis/core/pipeline.py.",
    }


@app.post("/api/work-orders/resolve", response_model=WorkOrderSession)
def api_resolve_work_order(req: WorkOrderResolveRequest) -> WorkOrderSession:
    """Parse and lock a Work Order # or QR scan, returning any prior local report & audit count."""
    try:
        return resolve_work_order_session(req.input, logs_dir=DEFAULT_LOGS_DIR)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/triage", response_model=TriageReport)
def api_triage(req: TriageRequest) -> TriageReport:
    """Execute parallel read-only triage for the selected platform(s) and return report."""
    wo = (req.qr_payload or req.work_order or req.ticket_id or "").strip()
    if not wo:
        raise HTTPException(status_code=400, detail="Work order number or QR code scan is required before running diagnosis.")
    return run_triage(
        targets=req.targets,
        work_order=req.work_order or req.ticket_id,
        qr_payload=req.qr_payload,
        source_path=req.source_path or None,
        dest_path=req.dest_path or None,
        expected_id=req.expected_id or None,
        diagnosis_scope=req.diagnosis_scope if req.diagnosis_scope in ("both", "hardware", "software") else "both",
        connection_type=req.connection_type,
        ai_choice=req.ai_choice,
    )


@app.get("/api/tickets")
def api_tickets() -> list[dict[str, str]]:
    """List recent intake ticket reports."""
    return list_recent_tickets(logs_dir=DEFAULT_LOGS_DIR, limit=30)


@app.get("/api/tickets/{ticket_id}/audit")
def api_ticket_audit(ticket_id: str) -> list[dict[str, object]]:
    """Return immutable audit entries for a specific ticket."""
    entries = read_audit_entries(ticket_id, logs_dir=DEFAULT_LOGS_DIR)
    if not entries:
        raise HTTPException(status_code=404, detail=f"No audit entries found for '{ticket_id}'.")
    return [entry.model_dump() for entry in entries]


@app.get("/api/tickets/{ticket_id}/report")
def api_ticket_report(ticket_id: str) -> dict[str, object]:
    """Return saved JSON report for a specific ticket."""
    report = read_saved_report(ticket_id, logs_dir=DEFAULT_LOGS_DIR)
    if report is None:
        raise HTTPException(status_code=404, detail=f"No report found for '{ticket_id}'.")
    data = report.model_dump()
    data["manual_suggestions"] = extract_manual_suggestions(report)
    data["pipeline_payload"] = build_pipeline_payload(report).model_dump()
    return data


@app.post("/api/tickets/{ticket_id}/pipeline-sync")
def api_ticket_pipeline_sync(ticket_id: str) -> dict[str, object]:
    """Return the structured company-pipeline payload and placeholder sync result."""
    report = read_saved_report(ticket_id, logs_dir=DEFAULT_LOGS_DIR)
    if report is None:
        raise HTTPException(status_code=404, detail=f"No report found for '{ticket_id}'.")
    payload = build_pipeline_payload(report)
    adapter = PipelineAdapterPlaceholder()
    return adapter.sync_report_stub(report.work_order, report.report_path or "", payload=payload)


@app.post("/api/tickets/{ticket_id}/ai-summary")
def api_ticket_ai_summary(ticket_id: str, engines: Optional[str] = Query(None)) -> dict[str, object]:
    """Generate an on-demand hardware/software diagnosis brief.

    Fans the saved report out to every configured AI engine (Ollama, Claude, Gemini/agy,
    optionally Codex) in parallel and returns each engine's brief. `?engines=` overrides,
    comma-separated.
    """
    report = read_saved_report(ticket_id, logs_dir=DEFAULT_LOGS_DIR)
    if report is None:
        raise HTTPException(status_code=404, detail=f"No report found for '{ticket_id}'.")
    requested = [e for e in engines.split(",") if e.strip()] if engines else None
    try:
        if requested is None or len(requested) > 1:
            result = synthesize_triage_ensemble(report, engines=requested)
            if not result["ok_engines"]:
                raise RuntimeError("every engine failed to answer")
            return result
        engine = requested[0].strip().lower()
        if engine == "ollama":
            return synthesize_triage_with_ollama(report)
        return synthesize_triage_ensemble(report, engines=[engine])["engines"][0]
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail=f"AI summary unavailable ({type(exc).__name__}: {exc}). Check OLLAMA_BASE_URL / OLLAMA_API_KEY and the 'claude'/'agy' bench agents in .env.",
        ) from exc


@app.get("/api/manuals/search")
def api_manuals_search(
    q: str = Query(..., min_length=1, description="Device model and/or replacement part"),
    platform: Optional[str] = Query(None, description="Platform hint: ios, macos, android, pc, ps5"),
) -> dict[str, object]:
    """Search local PDF manuals, iFixit replacement guides, and official OEM manual links."""
    try:
        return search_hardware_manuals(q, platform=platform)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/manuals/ifixit/{guide_id}")
def api_manuals_ifixit_guide(guide_id: int) -> dict[str, object]:
    """Fetch a full step-by-step iFixit hardware replacement guide (cached locally)."""
    try:
        return fetch_ifixit_guide(guide_id)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Unable to fetch iFixit guide {guide_id}: {exc}") from exc


@app.get("/api/manuals/local/{filename}")
def api_manuals_local_file(filename: str) -> FileResponse:
    """Serve a local manual PDF/markdown file from diagnosis/manuals/."""
    try:
        path = resolve_local_manual_path(filename)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return FileResponse(path)


DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>LA Tech // PS5Guys — Rapid Hardware &amp; Software Diagnosis</title>
<style>
  :root {
    --brand-red: #C1383A;
    --brand-red-dark: #a62c2e;
    --brand-blue: #4285F4;
    --bg: #f7f8fa;
    --panel: #ffffff;
    --panel-2: #fafafa;
    --surface-subtle: #f3f3f3;
    --border: #e4e6eb;
    --header-bg: #1d1d1f;
    --footer-bg: #272727;
    --footer-text: #D1D1D1;
    --text: #000000;
    --muted: #54595F;
    --star-gold: #FDC700;
    --ok: #34A853;
    --warn: #FBBC05;
    --crit: #EA4335;
    --halt: #a62c2e;
    --card-shadow: 0px 2px 12px rgba(0, 0, 0, 0.08);
    --radius-lg: 10px;
    --radius-sm: 6px;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; font-family: ui-sans-serif, system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
    background: var(--bg); color: var(--text); line-height: 1.45;
  }
  header {
    display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px;
    padding: 15px 24px; border-bottom: 3px solid var(--brand-red); background: var(--header-bg); color: #ffffff;
  }
  .brand { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
  .brand h1 { margin: 0; font-size: 1.2rem; font-weight: 800; letter-spacing: 0.02em; color: #ffffff; }
  .brand-accent { color: var(--brand-red); }
  .pill {
    font-size: 0.7rem; font-weight: 800; text-transform: uppercase; letter-spacing: 0.06em;
    padding: 4px 10px; border-radius: 999px; border: 1px solid var(--brand-red);
    background: var(--brand-red); color: #ffffff;
  }
  .pill-dark {
    background: #2c2c2e; border-color: #48484a; color: #e5e5ea;
  }
  .layout {
    max-width: 1260px; margin: 0 auto; padding: 20px;
    display: grid; grid-template-columns: 1fr 320px; gap: 20px;
  }
  @media (max-width: 980px) { .layout { grid-template-columns: 1fr; } }
  .card {
    background: var(--panel); border: 1px solid var(--border); border-radius: var(--radius-lg);
    padding: 18px; box-shadow: var(--card-shadow); margin-bottom: 18px;
  }
  .section-title {
    font-size: 0.8rem; font-weight: 800; text-transform: uppercase; letter-spacing: 0.08em;
    color: var(--brand-red); margin: 0 0 12px; display: flex; align-items: center; justify-content: space-between; gap: 8px;
  }
  .controls-row { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; }
  input[type="text"] {
    background: var(--panel); color: var(--text); border: 1px solid #d0d5dd;
    border-radius: var(--radius-sm); padding: 10px 12px; font-size: 0.94rem; min-width: 220px; flex: 1;
  }
  input[type="text"]:focus, select:focus { outline: 2px solid rgba(193, 56, 58, 0.25); border-color: var(--brand-red); }
  select {
    background: var(--panel); color: var(--text); border: 1px solid #d0d5dd;
    border-radius: var(--radius-sm); padding: 9px 10px; font-size: 0.88rem; width: 100%;
  }
  .intake-options {
    display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 10px; margin-top: 12px;
    padding: 12px; background: var(--surface-subtle); border: 1px solid var(--border); border-radius: var(--radius-sm);
  }
  .field-label {
    display: block; font-size: 0.72rem; font-weight: 800; text-transform: uppercase;
    letter-spacing: 0.05em; color: var(--muted); margin-bottom: 5px;
  }
  .btn {
    cursor: pointer; border-radius: var(--radius-sm); padding: 10px 15px; font-weight: 700;
    font-size: 0.86rem; border: 1px solid var(--border); background: var(--panel-2); color: var(--text);
    transition: 0.14s ease; white-space: nowrap;
  }
  .btn:hover { border-color: var(--brand-red); background: #ffffff; }
  .btn-primary { background: var(--brand-red); border-color: var(--brand-red-dark); color: #ffffff; }
  .btn-primary:hover { background: var(--brand-red-dark); }
  .btn-dark { background: var(--header-bg); border-color: #3a3a3c; color: #ffffff; }
  .btn-dark:hover { background: #333336; }
  .btn-sm { padding: 6px 11px; font-size: 0.78rem; }
  .wo-banner {
    display: none; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 10px;
    background: #1d1d1f; color: #ffffff; border-left: 5px solid var(--brand-red);
    border-radius: var(--radius-sm); padding: 12px 15px; margin-top: 12px;
  }
  .wo-banner.active { display: flex; }
  .wo-meta { font-size: 0.8rem; color: #d1d1d1; }
  .target-grid {
    display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: 12px; margin-top: 12px;
  }
  .target-grid.locked { opacity: 0.5; pointer-events: none; filter: grayscale(0.25); }
  .target-btn {
    cursor: pointer; text-align: left; background: var(--panel-2); color: var(--text);
    border: 1px solid var(--border); border-top: 3px solid var(--brand-red);
    border-radius: var(--radius-lg); padding: 14px; transition: 0.15s ease;
    box-shadow: 0 2px 6px rgba(0, 0, 0, 0.04);
  }
  .target-btn:hover {
    border-color: var(--brand-red); background: #ffffff; transform: translateY(-2px);
    box-shadow: var(--card-shadow);
  }
  .target-btn.primary-scan {
    background: var(--brand-red); border-color: var(--brand-red-dark); color: #ffffff;
  }
  .target-btn.primary-scan:hover { background: var(--brand-red-dark); }
  .target-btn.primary-scan .t-name,
  .target-btn.primary-scan .t-desc { color: #ffffff; opacity: 0.95; }
  .target-btn.running { opacity: 0.65; pointer-events: none; }
  .target-btn .t-name { font-weight: 800; font-size: 0.98rem; margin-bottom: 4px; color: var(--text); }
  .target-btn .t-desc { font-size: 0.76rem; color: var(--muted); }
  .recovery-box {
    background: var(--surface-subtle); border: 1px dashed #ACACAC; border-radius: var(--radius-lg);
    padding: 12px; margin-top: 12px;
  }
  .recovery-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 8px; }
  .tool-strip { display: flex; flex-wrap: wrap; gap: 6px; }
  .tool-chip {
    font-size: 0.72rem; padding: 3px 8px; border-radius: var(--radius-sm);
    border: 1px solid #3f4145; background: var(--footer-bg); color: var(--footer-text);
  }
  .tool-chip.ready { border-color: var(--ok); color: #ffffff; background: rgba(52, 168, 83, 0.28); }
  .badge {
    display: inline-block; font-size: 0.7rem; font-weight: 800; text-transform: uppercase;
    padding: 3px 8px; border-radius: var(--radius-sm); letter-spacing: 0.05em;
  }
  .b-ok { background: rgba(52, 168, 83, 0.14); color: #1e7e34; border: 1px solid rgba(52, 168, 83, 0.35); }
  .b-warn { background: rgba(253, 199, 0, 0.25); color: #7a5800; border: 1px solid #FDC700; }
  .b-critical { background: rgba(193, 56, 58, 0.14); color: var(--brand-red-dark); border: 1px solid var(--brand-red); }
  .b-halt { background: var(--brand-red-dark); color: #ffffff; }
  .b-unknown { background: #ececec; color: var(--muted); }
  .b-type { background: #eef2ff; color: #2b4580; border: 1px solid #c7d6ff; margin-right: 6px; }
  .b-type-hw { background: #fff3e6; color: #8c4400; border: 1px solid #ffd5a8; }
  .b-type-sf { background: #fdecec; color: var(--brand-red-dark); border: 1px solid #f5c2c2; }
  .action-bar { display: flex; flex-wrap: wrap; gap: 8px; margin: 12px 0; align-items: center; }
  .filter-pills { display: flex; gap: 6px; flex-wrap: wrap; margin-bottom: 12px; }
  .filter-pill {
    cursor: pointer; font-size: 0.75rem; font-weight: 700; padding: 4px 10px;
    border-radius: 999px; border: 1px solid var(--border); background: var(--panel-2); color: var(--muted);
  }
  .filter-pill.active { background: var(--header-bg); color: #ffffff; border-color: var(--header-bg); }
  .check-item {
    border: 1px solid var(--border); border-radius: var(--radius-lg); padding: 12px 14px;
    margin-bottom: 10px; background: var(--panel-2);
  }
  .check-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 6px; flex-wrap: wrap; }
  .check-name { font-weight: 700; font-size: 0.92rem; color: var(--text); }
  .check-cat {
    font-size: 0.72rem; font-weight: 800; color: var(--brand-red);
    text-transform: uppercase; margin-right: 6px;
  }
  .check-rec {
    font-size: 0.84rem; color: #6e4700; background: rgba(253, 199, 0, 0.18);
    border-left: 3px solid var(--star-gold); padding: 6px 10px; border-radius: 4px; margin-top: 8px;
  }
  .ai-box, .drawer-box {
    background: #1f1f1f; color: #f3f3f3; border-left: 4px solid var(--brand-red);
    border-radius: var(--radius-sm); padding: 14px; margin: 12px 0; font-size: 0.86rem; white-space: pre-wrap;
  }
  details { margin-top: 8px; }
  summary { cursor: pointer; font-size: 0.78rem; color: var(--muted); font-weight: 600; }
  pre {
    background: #1f1f1f; border: 1px solid #333; border-radius: var(--radius-sm); padding: 10px;
    font-size: 0.76rem; overflow-x: auto; color: #f3f3f3; margin: 8px 0 0;
  }
  .ticket-item {
    cursor: pointer; border: 1px solid var(--border); border-radius: var(--radius-sm); padding: 10px;
    margin-bottom: 8px; background: var(--panel-2); transition: 0.12s ease;
  }
  .ticket-item:hover { border-color: var(--brand-red); background: #ffffff; }
  .halt-banner {
    background: rgba(193, 56, 58, 0.12); border: 2px solid var(--brand-red-dark);
    border-radius: var(--radius-lg); padding: 12px; margin-bottom: 14px; color: var(--brand-red-dark);
  }
  .manual-card {
    border: 1px solid var(--border); border-radius: var(--radius-sm); padding: 10px 12px;
    margin-bottom: 8px; background: var(--panel-2);
  }
  .manual-card a { color: var(--brand-red); font-weight: 700; text-decoration: none; }
  .manual-card a:hover { text-decoration: underline; }
  .suggest-chip {
    cursor: pointer; font-size: 0.76rem; padding: 4px 9px; border-radius: 999px;
    background: rgba(193, 56, 58, 0.1); border: 1px solid var(--brand-red); color: var(--brand-red-dark);
    font-weight: 700;
  }
  footer {
    background: var(--footer-bg); color: var(--footer-text); padding: 14px 24px; margin-top: 20px;
    font-size: 0.78rem; display: flex; justify-content: space-between; flex-wrap: wrap; gap: 8px;
  }
  @media print {
    header, aside, #step1Card, #manualsCard, .action-bar, .filter-pills, footer { display: none !important; }
    .layout { display: block; padding: 0; }
    .card { box-shadow: none; border: none; padding: 0; }
  }
</style>
</head>
<body>
<header>
  <div class="brand">
    <h1>LA Tech <span class="brand-accent">//</span> PS5Guys Bench Diagnosis</h1>
    <span class="pill">STRICT Read-Only</span>
    <span id="ollamaPill" class="pill pill-dark">Ollama: checking...</span>
  </div>
  <div id="toolStrip" class="tool-strip"></div>
</header>

<div class="layout">
  <main>
    <div id="step1Card" class="card">
      <div class="section-title">
        <span>1. Work Order Intake (Required First)</span>
        <span id="woStepHint" style="color:var(--muted); font-weight:600; text-transform:none;">Scan QR or type WO # and press Enter</span>
      </div>
      <div class="controls-row">
        <input id="ticketInput" type="text" placeholder="Scan QR code or enter Work Order # (e.g. WO-1042 or 1042)" autofocus />
        <button type="button" class="btn btn-primary" onclick="lockWorkOrder()">Lock Work Order</button>
        <button type="button" class="btn" onclick="fillTempWorkOrder()">Temp WO</button>
      </div>

      <div class="intake-options">
        <div>
          <label class="field-label" for="focusSelect">Diagnosis Focus (Hardware / Software)</label>
          <select id="focusSelect">
            <option value="both" selected>Both (Hardware + Software)</option>
            <option value="hardware">Hardware Only</option>
            <option value="software">Software Only</option>
          </select>
        </div>
        <div>
          <label class="field-label" for="connectionSelect">Connection Type</label>
          <select id="connectionSelect">
            <option value="usb" selected>USB / Direct Cable</option>
            <option value="usb-c-dfu">USB-C / Thunderbolt (DFU / Target Disk)</option>
            <option value="uart-ttl">UART Serial (3.3V TTL / PS5)</option>
            <option value="sata-nvme-dock">SATA / NVMe Dock / Disk Image</option>
            <option value="local-host">Local Bench Host</option>
            <option value="wireless-lan">Wireless / Shop LAN</option>
          </select>
        </div>
        <div>
          <label class="field-label" for="aiChoiceSelect">AI Choice</label>
          <select id="aiChoiceSelect">
            <option value="ensemble" selected>Ensemble (Ollama + Claude + Gemini)</option>
            <option value="ollama">Ollama Only</option>
            <option value="claude">Claude Only</option>
            <option value="agy">Gemini (AGY) Only</option>
            <option value="codex">Codex (Read-Only Sandbox)</option>
            <option value="none">None (Deterministic Only)</option>
          </select>
        </div>
      </div>

      <div id="woBanner" class="wo-banner">
        <div>
          <strong style="font-size:1rem;">Active Work Order: <span id="activeWoText" style="color:var(--star-gold);"></span></strong>
          <div id="activeWoMeta" class="wo-meta"></div>
        </div>
        <button type="button" class="btn btn-sm" onclick="resetWorkOrder()">Next / Switch WO</button>
      </div>

      <div style="margin-top:16px;" class="section-title">
        <span>2. Select Device Platform (Fast Parallel Hardware &amp; Software Scan)</span>
      </div>
      <div id="targetGrid" class="target-grid locked">
        <button class="target-btn primary-scan" onclick="runDiagnosis(['all'], this)">
          <div class="t-name">Full Bench Scan</div>
          <div class="t-desc">All platforms in parallel (fastest)</div>
        </button>
        <button class="target-btn" onclick="runDiagnosis(['ios'], this)">
          <div class="t-name">iOS (iPhone / iPad)</div>
          <div class="t-desc">ideviceinfo, battery, storage, trust</div>
        </button>
        <button class="target-btn" onclick="runDiagnosis(['macos'], this)">
          <div class="t-name">macOS (Mac)</div>
          <div class="t-desc">APFS/HFS+, DFU/Target Disk, SIP/batt</div>
        </button>
        <button class="target-btn" onclick="runDiagnosis(['android'], this)">
          <div class="t-name">Android</div>
          <div class="t-desc">Batched ADB, thermals, /data, crashlog</div>
        </button>
        <button class="target-btn" onclick="runDiagnosis(['samsung'], this)">
          <div class="t-name">Samsung (Galaxy)</div>
          <div class="t-desc">Galaxy ADB, Knox, Download/Odin state</div>
        </button>
        <button class="target-btn" onclick="runDiagnosis(['pc'], this)">
          <div class="t-name">PC (Linux / Win)</div>
          <div class="t-desc">CPU, RAM, thermals, lsblk, lsusb</div>
        </button>
        <button class="target-btn" onclick="runDiagnosis(['ps5'], this)">
          <div class="t-name">PS5</div>
          <div class="t-desc">UART adapter, USB bus, Orbis triage</div>
        </button>
        <button class="target-btn" onclick="runDiagnosis(['ps4'], this)">
          <div class="t-name">PS4 (Slim / Pro)</div>
          <div class="t-desc">Syscon UART, 2.5&quot; SATA, Sony USB</div>
        </button>
        <button class="target-btn" onclick="runDiagnosis(['xbox'], this)">
          <div class="t-name">Xbox (One / Series)</div>
          <div class="t-desc">USB endpoints, storage dock, manuals</div>
        </button>
        <button class="target-btn" onclick="runDiagnosis(['switch'], this)">
          <div class="t-name">Nintendo Switch</div>
          <div class="t-desc">RCM / USB-C / Joy-Con / SD triage</div>
        </button>
        <button class="target-btn" onclick="runDiagnosis(['steam'], this)">
          <div class="t-name">Steam Deck</div>
          <div class="t-desc">SteamOS / Valve USB / NVMe &amp; thermals</div>
        </button>
        <button class="target-btn" onclick="runDiagnosis(['quest'], this)">
          <div class="t-name">Oculus / Meta Quest VR</div>
          <div class="t-desc">ADB VR telemetry, battery, storage</div>
        </button>
        <button class="target-btn" onclick="runDiagnosis(['data_recovery'], this)">
          <div class="t-name">Data Recovery</div>
          <div class="t-desc">1.5x space, SHA-256, I/O HALT scan</div>
        </button>
      </div>

      <div class="recovery-box">
        <div class="section-title" style="margin-bottom: 8px;">Optional Data Recovery Pre-Flight Parameters</div>
        <div class="recovery-grid">
          <input id="sourceInput" type="text" placeholder="Source image or block path (e.g. /path/disk.img)" />
          <input id="destInput" type="text" placeholder="Destination folder (1.5x free check)" />
          <input id="expectedIdInput" type="text" placeholder="Expected UUID / Serial / SHA-256 prefix" />
        </div>
      </div>
    </div>

    <div id="resultsCard" class="card">
      <div class="section-title">
        <span>3. Assessment Output</span>
        <span id="speedBadge" style="color:var(--muted); font-weight:700; text-transform:none;"></span>
      </div>
      <div id="resultsBody" style="color: var(--muted);">
        Lock a Work Order # in Step 1, then click a platform card to run a parallel read-only hardware &amp; software assessment.
      </div>
    </div>

    <div id="manualsCard" class="card">
      <div class="section-title">
        <span>4. Hardware Replacement Manuals (iFixit + OEM + Local PDFs)</span>
      </div>
      <div class="controls-row" style="margin-bottom:10px;">
        <input id="manualQueryInput" type="text" placeholder="Search model &amp; part (e.g. iPhone 15 Pro battery, PS5 HDMI, MacBook Pro screen)" />
        <button type="button" class="btn btn-primary" onclick="searchManuals()">Pull Manuals</button>
      </div>
      <div id="manualSuggestions" style="display:flex; flex-wrap:wrap; gap:6px; margin-bottom:10px;"></div>
      <div id="manualsBody" style="color: var(--muted); font-size:0.86rem;">
        Run a device diagnosis for automatic part suggestions, or search any device + component above.
      </div>
      <div id="guideDetailBox" style="display:none; margin-top:12px;"></div>
    </div>
  </main>

  <aside>
    <div class="card">
      <div class="section-title"><span>Recent Work Orders</span></div>
      <div id="ticketsList" style="color: var(--muted); font-size: 0.85rem;">Loading...</div>
    </div>
  </aside>
</div>

<footer>
  <span>LA Tech // PS5Guys Operational Safety Protocol — Zero-Destruction &amp; Audit-Logged</span>
  <span>Read-Only Hardware &amp; Software Triage · Every Action SHA-256 &amp; JSONL Recorded</span>
</footer>

<script>
let activeSession = null;
let currentReport = null;
let currentFilter = 'all';

function badgeClass(status) {
  return 'badge b-' + (status || 'unknown').toLowerCase();
}

function typeBadgeClass(checkType) {
  if (checkType === 'hardware') return 'badge b-type b-type-hw';
  if (checkType === 'safety') return 'badge b-type b-type-sf';
  return 'badge b-type';
}

function escapeHtml(str) {
  return String(str)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;')
    .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

document.getElementById('ticketInput').addEventListener('keydown', (e) => {
  if (e.key === 'Enter') {
    e.preventDefault();
    lockWorkOrder();
  }
});

document.getElementById('manualQueryInput').addEventListener('keydown', (e) => {
  if (e.key === 'Enter') {
    e.preventDefault();
    searchManuals();
  }
});

async function loadHealth() {
  try {
    const res = await fetch('/api/health');
    const data = await res.json();
    const strip = document.getElementById('toolStrip');
    strip.innerHTML = Object.entries(data.tools || {}).map(([name, ready]) =>
      `<span class="tool-chip ${ready ? 'ready' : ''}">${escapeHtml(name)}</span>`
    ).join('');
    const ol = data.ollama || {};
    const pill = document.getElementById('ollamaPill');
    pill.textContent = ol.configured
      ? `Ollama: ${ol.model}${ol.has_api_key ? ' (key)' : ''}`
      : 'Ollama: not configured';
  } catch (e) {
    console.error(e);
  }
}

async function loadTickets() {
  const box = document.getElementById('ticketsList');
  try {
    const res = await fetch('/api/tickets');
    const rows = await res.json();
    if (!rows.length) {
      box.innerHTML = 'No work orders recorded yet.';
      return;
    }
    box.innerHTML = rows.map(r => `
      <div class="ticket-item" onclick="loadTicket('${escapeHtml(r.ticket_id)}')">
        <div style="display:flex; justify-content:space-between; align-items:center;">
          <strong>${escapeHtml(r.work_order || r.ticket_id)}</strong>
          <span class="${badgeClass(r.overall_status)}">${escapeHtml(r.overall_status)}</span>
        </div>
        <div style="font-size:0.75rem; color:var(--muted); margin-top:4px;">${escapeHtml(r.categories)}</div>
      </div>
    `).join('');
  } catch (e) {
    box.innerHTML = 'Failed to load work orders.';
  }
}

function fillTempWorkOrder() {
  const now = new Date().toISOString().replace(/[-:T]/g, '').slice(0, 14);
  document.getElementById('ticketInput').value = 'WO-' + now;
  lockWorkOrder();
}

async function lockWorkOrder() {
  const raw = document.getElementById('ticketInput').value.trim();
  if (!raw) {
    document.getElementById('woStepHint').textContent = 'Enter or scan a Work Order # first!';
    document.getElementById('ticketInput').focus();
    return;
  }
  try {
    const res = await fetch('/api/work-orders/resolve', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ input: raw }),
    });
    const data = await res.json();
    if (!res.ok) {
      document.getElementById('woStepHint').textContent = data.detail || 'Invalid work order';
      return;
    }
    activeSession = data;
    document.getElementById('activeWoText').textContent = data.work_order;
    const metaParts = [
      data.qr_payload ? 'QR Scanned' : 'Manual Entry',
      data.has_existing_report ? `Prior status: ${data.last_overall_status.toUpperCase()} (${data.audit_entry_count} audit entries)` : 'New bench intake',
      data.pipeline_status,
    ];
    document.getElementById('activeWoMeta').textContent = metaParts.join(' · ');
    document.getElementById('woBanner').classList.add('active');
    document.getElementById('targetGrid').classList.remove('locked');
    document.getElementById('woStepHint').textContent = 'Work Order locked — select a platform below';
    if (data.existing_report) {
      await loadTicket(data.ticket_id, false);
    }
  } catch (e) {
    document.getElementById('woStepHint').textContent = 'Failed to resolve Work Order: ' + e;
  }
}

function resetWorkOrder() {
  activeSession = null;
  currentReport = null;
  document.getElementById('ticketInput').value = '';
  document.getElementById('woBanner').classList.remove('active');
  document.getElementById('targetGrid').classList.add('locked');
  document.getElementById('woStepHint').textContent = 'Scan QR or type WO # and press Enter';
  document.getElementById('speedBadge').textContent = '';
  document.getElementById('resultsBody').innerHTML = 'Ready for next Work Order — scan QR or enter WO # above.';
  document.getElementById('manualSuggestions').innerHTML = '';
  document.getElementById('ticketInput').focus();
}

async function loadTicket(ticketId, lockToo = true) {
  const res = await fetch('/api/tickets/' + encodeURIComponent(ticketId) + '/report');
  if (!res.ok) return;
  const report = await res.json();
  if (lockToo) {
    document.getElementById('ticketInput').value = report.work_order || report.ticket_id;
    activeSession = { work_order: report.work_order || report.ticket_id, ticket_id: report.ticket_id, qr_payload: report.qr_payload };
    document.getElementById('activeWoText').textContent = activeSession.work_order;
    document.getElementById('activeWoMeta').textContent = 'Loaded from local intake history';
    document.getElementById('woBanner').classList.add('active');
    document.getElementById('targetGrid').classList.remove('locked');
  }
  renderReport(report);
}

function setFilter(kind) {
  currentFilter = kind;
  if (currentReport) renderReport(currentReport);
}

function renderReport(report) {
  currentReport = report;
  const body = document.getElementById('resultsBody');
  document.getElementById('speedBadge').textContent = report.duration_ms ? `Completed in ${report.duration_ms} ms` : '';

  const haltHtml = (report.halt_reasons && report.halt_reasons.length)
    ? `<div class="halt-banner"><strong>HALT CONDITIONS TRIGGERED</strong><ul>${report.halt_reasons.map(r => `<li>${escapeHtml(r)}</li>`).join('')}</ul></div>`
    : '';

  const allChecks = report.checks || [];
  const visibleChecks = currentFilter === 'all'
    ? allChecks
    : allChecks.filter(c => (c.check_type || 'hardware') === currentFilter);

  const checksHtml = visibleChecks.map(chk => `
    <div class="check-item">
      <div class="check-head">
        <div>
          <span class="check-cat">${escapeHtml(chk.category)}</span>
          <span class="${typeBadgeClass(chk.check_type)}">${escapeHtml(chk.check_type || 'hardware')}</span>
          <span class="check-name">${escapeHtml(chk.name)}</span>
        </div>
        <span class="${badgeClass(chk.status)}">${escapeHtml(chk.status)}</span>
      </div>
      <div>${escapeHtml(chk.summary)}</div>
      ${chk.recommendation ? `<div class="check-rec">Next: ${escapeHtml(chk.recommendation)}</div>` : ''}
      ${chk.details && Object.keys(chk.details).length ? `<details><summary>Details</summary><pre>${escapeHtml(JSON.stringify(chk.details, null, 2))}</pre></details>` : ''}
    </div>
  `).join('');

  body.innerHTML = `
    <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px; margin-bottom:8px;">
      <div>
        <strong>Work Order:</strong> ${escapeHtml(report.work_order || report.ticket_id)}
        <span style="color:var(--muted); font-size:0.8rem; margin-left:8px;">Focus: ${escapeHtml((report.diagnosis_scope || 'both').toUpperCase())}</span>
        <span style="color:var(--muted); font-size:0.8rem; margin-left:8px;">Conn: ${escapeHtml(report.connection_type || 'usb')}</span>
        <span style="color:var(--muted); font-size:0.8rem; margin-left:8px;">AI: ${escapeHtml(report.ai_choice || 'ensemble')}</span>
      </div>
      <span class="${badgeClass(report.overall_status)}">${escapeHtml(report.overall_status)}</span>
    </div>
    <div class="check-rec" style="margin-bottom:10px; border-left-color:var(--brand-red); background:rgba(193,56,58,0.08); color:var(--text);">
      <strong>NO CORRECTIONS UNTIL TIMELINE APPROVED</strong> ·
      <strong>Estimated Time to Fix:</strong> ${escapeHtml(report.estimated_time_to_fix || 'Pending review')}
    </div>
    <div class="action-bar">
      <button type="button" class="btn btn-primary btn-sm" onclick="runAiSummary()">AI Summary (Ensemble: Ollama + Claude + agy)</button>
      <button type="button" class="btn btn-dark btn-sm" onclick="copyTechNotes()">Copy Tech Notes</button>
      <button type="button" class="btn btn-sm" onclick="previewPipelineSync()">Pipeline Sync</button>
      <button type="button" class="btn btn-sm" onclick="toggleAuditLog()">View Audit Log</button>
      <button type="button" class="btn btn-sm" onclick="window.print()">Print Intake Sheet</button>
      <button type="button" class="btn btn-sm" onclick="downloadReportJson()">Download JSON</button>
    </div>
    <div id="aiSummarySlot"></div>
    <div id="auditDrawerSlot"></div>
    <div id="pipelineSlot"></div>
    <div class="filter-pills">
      ${['all', 'hardware', 'software', 'safety'].map(f =>
        `<button type="button" class="filter-pill ${currentFilter === f ? 'active' : ''}" onclick="setFilter('${f}')">${f.toUpperCase()}</button>`
      ).join('')}
    </div>
    ${haltHtml}
    ${checksHtml || '<div style="color:var(--muted);">No checks match this filter.</div>'}
  `;

  // Populate auto-suggested hardware replacement manual chips
  const sugBox = document.getElementById('manualSuggestions');
  const suggestions = report.manual_suggestions || [];
  if (suggestions.length) {
    sugBox.innerHTML = '<span style="font-size:0.76rem; color:var(--muted); align-self:center;">Auto-suggested:</span>' +
      suggestions.map(s =>
        `<button type="button" class="suggest-chip" onclick="quickManualSearch('${escapeHtml(s.query)}', '${escapeHtml(s.platform)}')">${escapeHtml(s.query)}</button>`
      ).join('');
  }
}

async function runDiagnosis(targets, btn) {
  if (!activeSession) {
    await lockWorkOrder();
    if (!activeSession) return;
  }
  const allBtns = document.querySelectorAll('.target-btn');
  allBtns.forEach(b => b.classList.add('running'));
  document.getElementById('resultsBody').innerHTML = 'Running parallel read-only hardware &amp; software triage...';
  try {
    const payload = {
      targets,
      work_order: activeSession.work_order,
      qr_payload: activeSession.qr_payload || null,
      source_path: document.getElementById('sourceInput').value.trim() || null,
      dest_path: document.getElementById('destInput').value.trim() || null,
      expected_id: document.getElementById('expectedIdInput').value.trim() || null,
      diagnosis_scope: document.getElementById('focusSelect').value,
      connection_type: document.getElementById('connectionSelect').value,
      ai_choice: document.getElementById('aiChoiceSelect').value,
    };
    const res = await fetch('/api/triage', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const report = await res.json();
    if (!res.ok) {
      document.getElementById('resultsBody').innerHTML =
        `<span style="color:var(--crit); font-weight:700;">${escapeHtml(report.detail || 'Triage error')}</span>`;
      return;
    }
    // Fetch enriched report with manual suggestions + pipeline payload
    await loadTicket(report.ticket_id, false);
    loadTickets();
  } catch (e) {
    document.getElementById('resultsBody').innerHTML = `<span style="color:var(--crit);">Triage request failed: ${escapeHtml(e)}</span>`;
  } finally {
    allBtns.forEach(b => b.classList.remove('running'));
  }
}

async function runAiSummary() {
  if (!currentReport) return;
  const slot = document.getElementById('aiSummarySlot');
  const aiChoice = document.getElementById('aiChoiceSelect').value || currentReport.ai_choice || 'ensemble';
  if (aiChoice === 'none') {
    slot.innerHTML = '<div class="ai-box">AI Choice is set to <strong>None (Deterministic Only)</strong>. Pick an AI engine above to run an advisory brief.</div>';
    return;
  }
  const querySuffix = aiChoice === 'ensemble' ? '' : '?engines=' + encodeURIComponent(aiChoice);
  slot.innerHTML = `<div class="ai-box">Running analysis-only AI brief (${escapeHtml(aiChoice)})...</div>`;
  try {
    const res = await fetch('/api/tickets/' + encodeURIComponent(currentReport.ticket_id) + '/ai-summary' + querySuffix, { method: 'POST' });
    const data = await res.json();
    if (!res.ok) {
      slot.innerHTML = `<div class="ai-box">AI Summary unavailable: ${escapeHtml(data.detail || 'error')}</div>`;
      return;
    }
    if (data.engines) {
      const panels = data.engines.map(entry => {
        const head = entry.ok
          ? `<strong style="color:#34A853">✔ ${escapeHtml(entry.engine)} — ${escapeHtml(entry.model)} (${entry.elapsed_ms} ms)</strong>`
          : `<strong style="color:#C1383A">✘ ${escapeHtml(entry.engine)} — ${escapeHtml(String(entry.error || 'unavailable'))}</strong>`;
        const body = entry.ok ? `\\n\\n${escapeHtml(entry.summary)}` : '';
        return `<div class="ai-box">${head}${body}</div>`;
      }).join('\\n');
      slot.innerHTML = `<div class="ai-box"><strong>AI Triage Ensemble</strong> — engines answered: ${escapeHtml(data.ok_engines.join(', ') || 'none')}</div>\\n${panels}`;
    } else {
      slot.innerHTML = `<div class="ai-box"><strong>${escapeHtml(data.engine || 'Ollama')} AI Bench Brief (${escapeHtml(data.model)})</strong>\\n\\n${escapeHtml(data.summary)}</div>`;
    }
  } catch (e) {
    slot.innerHTML = `<div class="ai-box">AI Summary request failed: ${escapeHtml(e)}</div>`;
  }
}

async function copyTechNotes() {
  if (!currentReport) return;
  let notes = currentReport.pipeline_payload && currentReport.pipeline_payload.tech_notes;
  if (!notes) {
    const res = await fetch('/api/tickets/' + encodeURIComponent(currentReport.ticket_id) + '/pipeline-sync', { method: 'POST' });
    const data = await res.json();
    notes = data.payload && data.payload.tech_notes;
  }
  if (notes && navigator.clipboard) {
    await navigator.clipboard.writeText(notes);
    document.getElementById('pipelineSlot').innerHTML = '<div class="check-rec">Copied formatted technician diagnosis notes to clipboard — ready to paste into the company pipeline.</div>';
  }
}

async function previewPipelineSync() {
  if (!currentReport) return;
  const slot = document.getElementById('pipelineSlot');
  const res = await fetch('/api/tickets/' + encodeURIComponent(currentReport.ticket_id) + '/pipeline-sync', { method: 'POST' });
  const data = await res.json();
  slot.innerHTML = `<div class="drawer-box"><strong>Company Pipeline Sync (${escapeHtml(data.provider)})</strong>\nStatus: ${escapeHtml(data.note)}\n\n${escapeHtml(JSON.stringify(data.payload, null, 2))}</div>`;
}

async function toggleAuditLog() {
  if (!currentReport) return;
  const slot = document.getElementById('auditDrawerSlot');
  if (slot.innerHTML.trim()) {
    slot.innerHTML = '';
    return;
  }
  const res = await fetch('/api/tickets/' + encodeURIComponent(currentReport.ticket_id) + '/audit');
  const entries = await res.json();
  const rows = (Array.isArray(entries) ? entries : []).map(e =>
    `${e.timestamp_utc} | ${e.category} | ${e.action} | ${(e.command || []).join(' ') || e.target_path || e.note || '-'} | sha256=${(e.sha256 || '-').slice(0, 12)}`
  ).join('\n');
  slot.innerHTML = `<div class="drawer-box"><strong>Immutable Audit Log (${entries.length || 0} entries)</strong>\n${escapeHtml(rows)}</div>`;
}

function downloadReportJson() {
  if (!currentReport) return;
  const blob = new Blob([JSON.stringify(currentReport, null, 2)], { type: 'application/json' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = `${currentReport.ticket_id || 'report'}.report.json`;
  a.click();
  URL.revokeObjectURL(url);
}

function quickManualSearch(query, platform) {
  document.getElementById('manualQueryInput').value = query;
  searchManuals(platform);
}

async function searchManuals(platform = '') {
  const q = document.getElementById('manualQueryInput').value.trim();
  if (!q) return;
  const body = document.getElementById('manualsBody');
  document.getElementById('guideDetailBox').style.display = 'none';
  body.innerHTML = 'Pulling hardware replacement manuals...';
  try {
    const url = `/api/manuals/search?q=${encodeURIComponent(q)}${platform ? '&platform=' + encodeURIComponent(platform) : ''}`;
    const res = await fetch(url);
    const data = await res.json();
    const localHtml = (data.local_manuals || []).map(m =>
      `<div class="manual-card"><strong>[LOCAL PDF]</strong> <a href="${escapeHtml(m.url)}" target="_blank">${escapeHtml(m.filename)}</a></div>`
    ).join('');
    const guidesHtml = (data.ifixit_guides || []).map(g =>
      `<div class="manual-card">
        <div style="display:flex; justify-content:space-between; gap:8px; align-items:center;">
          <a href="${escapeHtml(g.url)}" target="_blank">${escapeHtml(g.title)}</a>
          ${g.guide_id ? `<button type="button" class="btn btn-sm" onclick="openIfixitGuide(${g.guide_id})">View Steps</button>` : ''}
        </div>
        ${g.summary ? `<div style="font-size:0.78rem; color:var(--muted); margin-top:4px;">${escapeHtml(g.summary)}</div>` : ''}
      </div>`
    ).join('');
    const oemHtml = (data.oem_links || []).map(l =>
      `<div class="manual-card"><strong>${escapeHtml(l.source)}:</strong> <a href="${escapeHtml(l.url)}" target="_blank">${escapeHtml(l.title)}</a></div>`
    ).join('');
    body.innerHTML = `
      <div style="font-size:0.78rem; color:var(--muted); margin-bottom:8px;">
        Resolved query: <strong>${escapeHtml(data.normalized_query)}</strong> · iFixit source: ${escapeHtml(data.source_status)}
      </div>
      ${localHtml}
      ${guidesHtml}
      ${oemHtml}
    `;
  } catch (e) {
    body.innerHTML = `<span style="color:var(--crit);">Manual lookup failed: ${escapeHtml(e)}</span>`;
  }
}

async function openIfixitGuide(guideId) {
  const box = document.getElementById('guideDetailBox');
  box.style.display = 'block';
  box.innerHTML = '<div class="drawer-box">Loading step-by-step hardware replacement guide...</div>';
  try {
    const res = await fetch('/api/manuals/ifixit/' + encodeURIComponent(guideId));
    const g = await res.json();
    if (!res.ok) {
      box.innerHTML = `<div class="drawer-box">${escapeHtml(g.detail || 'Guide unavailable')}</div>`;
      return;
    }
    const stepsText = (g.steps || []).map(s =>
      `Step ${s.number}: ${s.title}\n` + (s.instructions || []).map(i => `  - ${i}`).join('\n')
    ).join('\n\n');
    box.innerHTML = `<div class="drawer-box"><strong>${escapeHtml(g.title)}</strong> (${escapeHtml(g.difficulty)} · ${escapeHtml(g.time_required)})
Tools: ${escapeHtml((g.tools || []).join(', ') || 'See guide')}
Parts: ${escapeHtml((g.parts || []).join(', ') || 'See guide')}
Link: ${escapeHtml(g.url)}

${escapeHtml(stepsText)}</div>`;
  } catch (e) {
    box.innerHTML = `<div class="drawer-box">Failed to load guide: ${escapeHtml(e)}</div>`;
  }
}

loadHealth();
loadTickets();
</script>
</body>
</html>
"""


@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    """Serve the self-contained LA Tech / PS5Guys rapid-intake Web UI."""
    return HTMLResponse(content=DASHBOARD_HTML)

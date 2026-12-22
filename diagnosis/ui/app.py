"""FastAPI Web UI and JSON API for LA Tech rapid read-only diagnostics."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from diagnosis.core.audit import list_recent_tickets, read_audit_entries
from diagnosis.core.models import TriageReport
from diagnosis.core.pipeline import PipelineAdapterPlaceholder
from diagnosis.core.runner import run_triage
from diagnosis.ui.servers import build_placeholder_router

app = FastAPI(
    title="LA Tech — Rapid Intake & Diagnosis Console",
    description="Read-only hardware, iOS, Android, PC, and Data Recovery pre-flight console.",
    version="0.1.0",
)
app.include_router(build_placeholder_router())


class TriageRequest(BaseModel):
    """Payload to trigger a read-only triage run from the Web UI."""

    targets: list[str] = Field(default_factory=lambda: ["all"])
    work_order: Optional[str] = None
    qr_payload: Optional[str] = None
    ticket_id: Optional[str] = None
    source_path: Optional[str] = None
    dest_path: Optional[str] = None
    expected_id: Optional[str] = None


@app.get("/api/health")
def api_health() -> dict[str, object]:
    """Return service health and CLI diagnostic tool readiness."""
    tools = {
        name: bool(shutil.which(name))
        for name in ("idevice_id", "ideviceinfo", "adb", "fastboot", "lsblk", "smartctl", "ddrescue", "sha256sum", "agy", "ollama", "hermes", "opencode")
    }
    return {"status": "ok", "mode": "read_only", "tools": tools}


@app.get("/api/pipeline")
def api_pipeline_status() -> dict[str, object]:
    """Placeholder endpoint for external shop work-order pipeline status."""
    adapter = PipelineAdapterPlaceholder()
    return {
        "connected": False,
        "provider": adapter.provider_name,
        "status": "pending_integration",
        "note": "Work orders are stored locally until external pipeline connector is configured.",
    }


@app.post("/api/triage", response_model=TriageReport)
def api_triage(req: TriageRequest) -> TriageReport:
    """Execute read-only triage for the selected domain(s) and return report."""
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
    )


@app.get("/api/tickets")
def api_tickets() -> list[dict[str, str]]:
    """List recent intake ticket reports."""
    return list_recent_tickets(limit=30)


@app.get("/api/tickets/{ticket_id}/audit")
def api_ticket_audit(ticket_id: str) -> list[dict[str, object]]:
    """Return immutable audit entries for a specific ticket."""
    entries = read_audit_entries(ticket_id)
    if not entries:
        raise HTTPException(status_code=404, detail=f"No audit entries found for '{ticket_id}'.")
    return [entry.model_dump() for entry in entries]


@app.get("/api/tickets/{ticket_id}/report")
def api_ticket_report(ticket_id: str) -> dict[str, object]:
    """Return saved JSON report for a specific ticket."""
    import json

    from diagnosis.core.audit import DEFAULT_LOGS_DIR, sanitize_ticket_id

    path = Path(DEFAULT_LOGS_DIR) / f"{sanitize_ticket_id(ticket_id)}.report.json"
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"No report found for '{ticket_id}'.")
    return json.loads(path.read_text(encoding="utf-8"))


DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>LA Tech — Rapid Intake &amp; Diagnosis</title>
<style>
  :root {
    --brand-red: #C1383A;
    --brand-red-dark: #a62c2e;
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
    --crit: #C1383A;
    --halt: #a62c2e;
    --card-shadow: 0px 0px 10px 0px rgba(0, 0, 0, 0.13);
    --radius-lg: 10px;
    --radius-sm: 5px;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; font-family: ui-sans-serif, system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
    background: var(--bg); color: var(--text); line-height: 1.45;
  }
  header {
    display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px;
    padding: 16px 24px; border-bottom: 3px solid var(--brand-red); background: var(--header-bg); color: #ffffff;
  }
  .brand { display: flex; align-items: center; gap: 12px; }
  .brand h1 { margin: 0; font-size: 1.25rem; font-weight: 800; letter-spacing: 0.02em; color: #ffffff; }
  .brand-accent { color: var(--brand-red); }
  .pill {
    font-size: 0.72rem; font-weight: 800; text-transform: uppercase; letter-spacing: 0.06em;
    padding: 4px 10px; border-radius: 999px; border: 1px solid var(--brand-red);
    background: var(--brand-red); color: #ffffff;
  }
  .layout {
    max-width: 1140px; margin: 0 auto; padding: 22px 20px;
    display: grid; grid-template-columns: 1fr 310px; gap: 20px;
  }
  @media (max-width: 960px) { .layout { grid-template-columns: 1fr; } }
  .card {
    background: var(--panel); border: 1px solid var(--border); border-radius: var(--radius-lg);
    padding: 18px; box-shadow: var(--card-shadow);
  }
  .section-title {
    font-size: 0.82rem; font-weight: 800; text-transform: uppercase; letter-spacing: 0.08em;
    color: var(--brand-red); margin: 0 0 12px;
  }
  .controls-row { display: flex; flex-wrap: wrap; gap: 10px; margin-bottom: 14px; }
  input[type="text"] {
    background: var(--panel); color: var(--text); border: 1px solid #d0d5dd;
    border-radius: var(--radius-sm); padding: 9px 12px; font-size: 0.92rem; min-width: 210px; flex: 1;
  }
  input[type="text"]:focus { outline: 2px solid rgba(193, 56, 58, 0.25); border-color: var(--brand-red); }
  .target-grid {
    display: grid; grid-template-columns: repeat(auto-fit, minmax(165px, 1fr)); gap: 12px; margin-bottom: 14px;
  }
  .target-btn {
    cursor: pointer; text-align: left; background: var(--panel-2); color: var(--text);
    border: 1px solid var(--border); border-top: 3px solid var(--brand-red);
    border-radius: var(--radius-lg); padding: 14px; transition: 0.15s ease;
    box-shadow: 0 2px 6px rgba(0, 0, 0, 0.05);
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
  .target-btn .t-name { font-weight: 800; font-size: 1rem; margin-bottom: 4px; color: var(--text); }
  .target-btn .t-desc { font-size: 0.78rem; color: var(--muted); }
  .recovery-box {
    background: var(--surface-subtle); border: 1px dashed #ACACAC; border-radius: var(--radius-lg);
    padding: 12px; margin-top: 8px;
  }
  .recovery-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 8px; }
  .tool-strip { display: flex; flex-wrap: wrap; gap: 6px; }
  .tool-chip {
    font-size: 0.74rem; padding: 3px 8px; border-radius: var(--radius-sm);
    border: 1px solid #3f4145; background: var(--footer-bg); color: var(--footer-text);
  }
  .tool-chip.ready { border-color: var(--ok); color: #ffffff; background: rgba(52, 168, 83, 0.25); }
  .badge {
    display: inline-block; font-size: 0.72rem; font-weight: 800; text-transform: uppercase;
    padding: 3px 9px; border-radius: var(--radius-sm); letter-spacing: 0.05em;
  }
  .b-ok { background: rgba(52, 168, 83, 0.14); color: #1e7e34; border: 1px solid rgba(52, 168, 83, 0.35); }
  .b-warn { background: rgba(253, 199, 0, 0.25); color: #8a6400; border: 1px solid #FDC700; }
  .b-critical { background: rgba(193, 56, 58, 0.14); color: var(--brand-red-dark); border: 1px solid var(--brand-red); }
  .b-halt { background: var(--brand-red-dark); color: #ffffff; }
  .b-unknown { background: #ececec; color: var(--muted); }
  .check-item {
    border: 1px solid var(--border); border-radius: var(--radius-lg); padding: 12px 14px;
    margin-bottom: 10px; background: var(--panel-2);
  }
  .check-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 6px; }
  .check-name { font-weight: 700; font-size: 0.92rem; color: var(--text); }
  .check-cat {
    font-size: 0.72rem; font-weight: 800; color: var(--brand-red);
    text-transform: uppercase; margin-right: 8px;
  }
  .check-rec {
    font-size: 0.84rem; color: #7a4f00; background: rgba(253, 199, 0, 0.16);
    border-left: 3px solid var(--star-gold); padding: 5px 9px; border-radius: 4px; margin-top: 8px;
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
  footer {
    max-width: 1140px; margin: 8px auto 24px; padding: 0 20px;
    font-size: 0.78rem; color: var(--muted); display: flex; justify-content: space-between;
  }
</style>
</head>
<body>
<header>
  <div class="brand">
    <h1>LA Tech <span class="brand-accent">//</span> Rapid Intake &amp; Diagnosis</h1>
    <span class="pill">STRICT Read-Only Mode</span>
  </div>
  <div id="toolStrip" class="tool-strip"></div>
</header>

<div class="layout">
  <main>
    <div class="card" style="margin-bottom: 18px;">
      <h2 class="section-title">1. Scan QR / Enter Work Order, Then Click Target</h2>
      <div class="controls-row">
        <input id="ticketInput" type="text" placeholder="Scan QR code or enter Work Order # (e.g. WO-1042) — required" autofocus />
        <button type="button" class="target-btn" style="padding:9px 14px; border-top-width:1px;" onclick="fillTempWorkOrder()">
          <span class="t-name" style="font-size:0.85rem;">Temp WO</span>
        </button>
      </div>
      <div class="target-grid">
        <button class="target-btn primary-scan" onclick="runDiagnosis(['all'], this)">
          <div class="t-name">Full Bench Scan</div>
          <div class="t-desc">Apple + Android + PC + Recovery pre-flight</div>
        </button>
        <button class="target-btn" onclick="runDiagnosis(['apple'], this)">
          <div class="t-name">Apple / iOS</div>
          <div class="t-desc">ideviceinfo, battery, storage, trust state</div>
        </button>
        <button class="target-btn" onclick="runDiagnosis(['android'], this)">
          <div class="t-name">Android</div>
          <div class="t-desc">ADB/Fastboot, props, battery, /data, crashlog</div>
        </button>
        <button class="target-btn" onclick="runDiagnosis(['pc'], this)">
          <div class="t-name">PC / Linux</div>
          <div class="t-desc">CPU, RAM, disks, lsblk, local AI tools</div>
        </button>
        <button class="target-btn" onclick="runDiagnosis(['data_recovery'], this)">
          <div class="t-name">Data Recovery</div>
          <div class="t-desc">Pre-flight, 1.5x capacity, SHA-256, I/O scan</div>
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
      <h2 class="section-title">2. Assessment Output</h2>
      <div id="resultsBody" style="color: var(--muted);">
        Click any device or bench button above to run a read-only assessment in seconds.
      </div>
    </div>
  </main>

  <aside>
    <div class="card">
      <h2 class="section-title">Recent Intake Tickets</h2>
      <div id="ticketsList" style="color: var(--muted); font-size: 0.85rem;">Loading...</div>
    </div>
  </aside>
</div>

<footer>
  <span>LA Tech Operational Safety Protocol — Zero-Destruction &amp; Audit-Logged</span>
  <span>Every action SHA-256 &amp; JSONL recorded</span>
</footer>

<script>
function badgeClass(status) {
  return 'badge b-' + (status || 'unknown').toLowerCase();
}

function escapeHtml(str) {
  return String(str)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;')
    .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

async function loadHealth() {
  try {
    const res = await fetch('/api/health');
    const data = await res.json();
    const strip = document.getElementById('toolStrip');
    strip.innerHTML = Object.entries(data.tools || {}).map(([name, ready]) =>
      `<span class="tool-chip ${ready ? 'ready' : ''}">${escapeHtml(name)}</span>`
    ).join('');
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
      box.innerHTML = 'No intake tickets recorded yet.';
      return;
    }
    box.innerHTML = rows.map(r => `
      <div class="ticket-item" onclick="loadTicket('${escapeHtml(r.ticket_id)}')">
        <div style="display:flex; justify-content:space-between; align-items:center;">
          <strong>${escapeHtml(r.ticket_id)}</strong>
          <span class="${badgeClass(r.overall_status)}">${escapeHtml(r.overall_status)}</span>
        </div>
        <div style="font-size:0.75rem; color:var(--muted); margin-top:4px;">${escapeHtml(r.categories)}</div>
      </div>
    `).join('');
  } catch (e) {
    box.innerHTML = 'Failed to load tickets.';
  }
}

async function loadTicket(ticketId) {
  const res = await fetch('/api/tickets/' + encodeURIComponent(ticketId) + '/report');
  if (!res.ok) return;
  const report = await res.json();
  renderReport(report);
}

function renderReport(report) {
  const body = document.getElementById('resultsBody');
  const haltHtml = (report.halt_reasons && report.halt_reasons.length)
    ? `<div class="halt-banner"><strong>HALT CONDITIONS TRIGGERED</strong><ul>${report.halt_reasons.map(r => `<li>${escapeHtml(r)}</li>`).join('')}</ul></div>`
    : '';

  const checksHtml = (report.checks || []).map(chk => `
    <div class="check-item">
      <div class="check-head">
        <div>
          <span class="check-cat">${escapeHtml(chk.category)}</span>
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
    <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px; margin-bottom:12px;">
      <div>
        <strong>Work Order:</strong> ${escapeHtml(report.work_order || report.ticket_id)}
        <span style="color:var(--muted); font-size:0.8rem; margin-left:8px;">Pipeline: ${escapeHtml(report.pipeline_status || 'pending')}</span>
        <span style="color:var(--muted); font-size:0.8rem; margin-left:8px;">Audit: ${escapeHtml(report.audit_log_path)}</span>
      </div>
      <span class="${badgeClass(report.overall_status)}">${escapeHtml(report.overall_status)}</span>
    </div>
    ${haltHtml}
    ${checksHtml}
  `;
}

function fillTempWorkOrder() {
  const now = new Date().toISOString().replace(/[-:T]/g, '').slice(0, 14);
  document.getElementById('ticketInput').value = 'WO-' + now;
}

async function runDiagnosis(targets, btn) {
  const woInput = document.getElementById('ticketInput').value.trim();
  if (!woInput) {
    document.getElementById('resultsBody').innerHTML =
      '<span style="color:var(--crit); font-weight:700;">Scan a QR code or enter a Work Order number first before starting diagnosis.</span>';
    document.getElementById('ticketInput').focus();
    return;
  }
  const allBtns = document.querySelectorAll('.target-btn');
  allBtns.forEach(b => b.classList.add('running'));
  document.getElementById('resultsBody').innerHTML = 'Running read-only triage...';
  try {
    const payload = {
      targets,
      work_order: woInput,
      qr_payload: (woInput.startsWith('{') || woInput.startsWith('http') || woInput.includes(':') || woInput.includes('=')) ? woInput : null,
      source_path: document.getElementById('sourceInput').value.trim() || null,
      dest_path: document.getElementById('destInput').value.trim() || null,
      expected_id: document.getElementById('expectedIdInput').value.trim() || null,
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
    renderReport(report);
    loadTickets();
  } catch (e) {
    document.getElementById('resultsBody').innerHTML = `<span style="color:var(--crit);">Triage request failed: ${escapeHtml(e)}</span>`;
  } finally {
    allBtns.forEach(b => b.classList.remove('running'));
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
    """Serve the self-contained LA Tech rapid-intake Web UI."""
    return HTMLResponse(content=DASHBOARD_HTML)

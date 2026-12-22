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

function appendSymptom(phrase) {
  const el = document.getElementById('symptomInput');
  const current = el.value.trim();
  if (!current) {
    el.value = phrase;
  } else if (!current.toLowerCase().includes(phrase.toLowerCase())) {
    el.value = current + '; ' + phrase;
  }
  el.focus();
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

document.getElementById('woSearchInput').addEventListener('input', () => {
  loadTickets();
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

async function loadDbStats() {
  try {
    const res = await fetch('/api/db/stats');
    if (!res.ok) return;
    const st = await res.json();
    document.getElementById('dbStatsRow').innerHTML =
      `<span><strong>${st.work_orders_total || 0}</strong> WOs</span> · <span><strong>${st.triage_runs_total || 0}</strong> runs</span>`;
  } catch (e) {
    console.error(e);
  }
}

async function loadTickets() {
  const box = document.getElementById('ticketsList');
  const q = (document.getElementById('woSearchInput').value || '').trim();
  try {
    const url = q ? '/api/db/work-orders?q=' + encodeURIComponent(q) : '/api/tickets';
    const res = await fetch(url);
    const rows = await res.json();
    if (!rows.length) {
      box.innerHTML = q ? 'No matching work orders in SQL DB.' : 'No work orders recorded yet.';
      return;
    }
    box.innerHTML = rows.map(r => `
      <div class="ticket-item" onclick="loadTicket('${escapeHtml(r.ticket_id)}')">
        <div style="display:flex; justify-content:space-between; align-items:center;">
          <strong>${escapeHtml(r.work_order || r.ticket_id)}</strong>
          <span class="${badgeClass(r.overall_status)}">${escapeHtml(r.overall_status)}</span>
        </div>
        <div style="font-size:0.75rem; color:var(--muted); margin-top:4px;">${escapeHtml(r.categories || '')}</div>
        ${r.symptom_note ? `<div style="font-size:0.74rem; color:#6e4700; margin-top:3px;">${escapeHtml(r.symptom_note)}</div>` : ''}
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
    document.getElementById('targetGrid').classList.remove('needs-wo');
    document.getElementById('woStepHint').textContent = 'Work Order locked — enter failure note & select platform below';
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
  document.getElementById('symptomInput').value = '';
  document.getElementById('woBanner').classList.remove('active');
  document.getElementById('targetGrid').classList.add('needs-wo');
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
    if (report.symptom_note) document.getElementById('symptomInput').value = report.symptom_note;
    activeSession = { work_order: report.work_order || report.ticket_id, ticket_id: report.ticket_id, qr_payload: report.qr_payload };
    document.getElementById('activeWoText').textContent = activeSession.work_order;
    document.getElementById('activeWoMeta').textContent = 'Loaded from local intake history';
    document.getElementById('woBanner').classList.add('active');
    document.getElementById('targetGrid').classList.remove('needs-wo');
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

  const lookingForHtml = report.symptom_note
    ? `<div class="looking-for-banner"><strong style="color:var(--star-gold);">LOOKING FOR (REPORTED FAILURE):</strong> ${escapeHtml(report.symptom_note)}</div>`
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
    ${lookingForHtml}
    <div class="check-rec" style="margin-bottom:10px; border-left-color:var(--brand-red); background:rgba(193,56,58,0.08); color:var(--text);">
      <strong>NO CORRECTIONS UNTIL TIMELINE APPROVED</strong> ·
      <strong>Estimated Time to Fix:</strong> ${escapeHtml(report.estimated_time_to_fix || 'Pending review')}
    </div>
    <div class="action-bar">
      <button type="button" class="btn btn-primary btn-sm" onclick="runAiSummary()">AI Summary</button>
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
  const rawWo = document.getElementById('ticketInput').value.trim();
  if (!activeSession || (rawWo && rawWo !== activeSession.work_order && rawWo !== activeSession.qr_payload)) {
    if (!rawWo) {
      document.getElementById('woStepHint').innerHTML = '<strong style="color:var(--brand-red);">Enter a Work Order # (or click Temp WO) first!</strong>';
      document.getElementById('resultsBody').innerHTML = '<span style="color:var(--brand-red); font-weight:700;">Enter a Work Order # above (or click Temp WO), then click any platform card.</span>';
      document.getElementById('ticketInput').focus();
      document.getElementById('ticketInput').scrollIntoView({ behavior: 'smooth', block: 'center' });
      return;
    }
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
      symptom_note: document.getElementById('symptomInput').value.trim() || null,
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
    await loadTicket(report.ticket_id, false);
    loadTickets();
    loadDbStats();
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
        const body = entry.ok ? `\n\n${escapeHtml(entry.summary)}` : '';
        return `<div class="ai-box">${head}${body}</div>`;
      }).join('\n');
      slot.innerHTML = `<div class="ai-box"><strong>AI Triage Ensemble</strong> — engines answered: ${escapeHtml((data.ok_engines || []).join(', ') || 'none')}</div>\n${panels}`;
    } else {
      slot.innerHTML = `<div class="ai-box"><strong>${escapeHtml(data.engine || 'Ollama')} AI Bench Brief (${escapeHtml(data.model)})</strong>\n\n${escapeHtml(data.summary)}</div>`;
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
loadDbStats();
loadTickets();

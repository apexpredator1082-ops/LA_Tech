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

function safeHref(url) {
  const raw = String(url || '').trim();
  if (!raw) return '#';
  if (raw.startsWith('/')) return raw;
  try {
    const parsed = new URL(raw, window.location.origin);
    if (parsed.protocol === 'http:' || parsed.protocol === 'https:') {
      return parsed.href;
    }
  } catch {
    return '#';
  }
  return '#';
}

function el(tag, attrs, ...children) {
  const node = document.createElement(tag);
  if (attrs) {
    Object.entries(attrs).forEach(([key, val]) => {
      if (val === null || val === undefined || val === false) return;
      if (key === 'className') {
        node.className = val;
      } else if (key === 'style' && typeof val === 'object') {
        Object.assign(node.style, val);
      } else if (key === 'style') {
        node.setAttribute('style', val);
      } else if (key.startsWith('on') && typeof val === 'function') {
        node.addEventListener(key.slice(2).toLowerCase(), val);
      } else {
        node.setAttribute(key, String(val));
      }
    });
  }
  children.flat().forEach((child) => {
    if (child === null || child === undefined || child === false) return;
    if (typeof child === 'string' || typeof child === 'number') {
      node.appendChild(document.createTextNode(String(child)));
    } else {
      node.appendChild(child);
    }
  });
  return node;
}

function sanitizeId(raw) {
  return encodeURIComponent(String(raw || '').replace(/[^A-Za-z0-9._-]/g, ''));
}

const ALLOWED_API_PREFIXES = [
  '/api/health',
  '/api/db/',
  '/api/tickets',
  '/api/work-orders/',
  '/api/triage',
  '/api/manuals/',
  '/api/auth/',
];

function sameOriginFetch(path, options) {
  const target = new URL(path, window.location.origin);
  const allowedPrefix = ALLOWED_API_PREFIXES.some((prefix) => target.pathname.startsWith(prefix));
  if (target.origin !== window.location.origin || !allowedPrefix || target.pathname.includes('..')) {
    throw new Error('Blocked disallowed or cross-origin API request');
  }
  const safeUrl = target.pathname + target.search;
  const fetchOpts = Object.assign({ credentials: 'same-origin' }, options || {});
  return fetch(safeUrl, fetchOpts); // nosemgrep: rules_lgpl_javascript_ssrf_rule-node-ssrf
}

function appendSymptom(phrase) {
  const input = document.getElementById('symptomInput');
  const current = input.value.trim();
  if (!current) {
    input.value = phrase;
  } else if (!current.toLowerCase().includes(phrase.toLowerCase())) {
    input.value = current + '; ' + phrase;
  }
  input.focus();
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
    const res = await sameOriginFetch('/api/health');
    const data = await res.json();
    const strip = document.getElementById('toolStrip');
    const chips = Object.entries(data.tools || {}).map(([name, ready]) =>
      el('span', { className: `tool-chip ${ready ? 'ready' : ''}` }, name)
    );
    strip.replaceChildren(...chips);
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
    const res = await sameOriginFetch('/api/db/stats');
    if (!res.ok) return;
    const st = await res.json();
    const row = document.getElementById('dbStatsRow');
    row.replaceChildren(
      el('span', null, el('strong', null, st.work_orders_total || 0), ' WOs'),
      ' · ',
      el('span', null, el('strong', null, st.triage_runs_total || 0), ' runs')
    );
  } catch (e) {
    console.error(e);
  }
}

async function loadTickets() {
  const box = document.getElementById('ticketsList');
  const q = (document.getElementById('woSearchInput').value || '').trim();
  try {
    const path = q ? '/api/db/work-orders?q=' + encodeURIComponent(q) : '/api/tickets';
    const res = await sameOriginFetch(path);
    const rows = await res.json();
    if (!rows.length) {
      box.textContent = q ? 'No matching work orders in SQL DB.' : 'No work orders recorded yet.';
      return;
    }
    const items = rows.map((r) =>
      el(
        'div',
        { className: 'ticket-item', onClick: () => loadTicket(r.ticket_id) },
        el(
          'div',
          { style: 'display:flex; justify-content:space-between; align-items:center;' },
          el('strong', null, r.work_order || r.ticket_id),
          el('span', { className: badgeClass(r.overall_status) }, r.overall_status)
        ),
        el('div', { style: 'font-size:0.75rem; color:var(--muted); margin-top:4px;' }, r.categories || ''),
        r.symptom_note
          ? el('div', { style: 'font-size:0.74rem; color:#6e4700; margin-top:3px;' }, r.symptom_note)
          : null
      )
    );
    box.replaceChildren(...items);
  } catch {
    box.textContent = 'Failed to load work orders.';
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
    const res = await sameOriginFetch('/api/work-orders/resolve', {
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
      data.has_existing_report
        ? `Prior status: ${data.last_overall_status.toUpperCase()} (${data.audit_entry_count} audit entries)`
        : 'New bench intake',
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
  document.getElementById('resultsBody').textContent = 'Ready for next Work Order — scan QR or enter WO # above.';
  document.getElementById('manualSuggestions').replaceChildren();
  document.getElementById('ticketInput').focus();
}

async function loadTicket(ticketId, lockToo = true) {
  const safeTicket = sanitizeId(ticketId);
  const res = await sameOriginFetch(`/api/tickets/${safeTicket}/report`);
  if (!res.ok) return;
  const report = await res.json();
  if (lockToo) {
    document.getElementById('ticketInput').value = report.work_order || report.ticket_id;
    if (report.symptom_note) document.getElementById('symptomInput').value = report.symptom_note;
    activeSession = {
      work_order: report.work_order || report.ticket_id,
      ticket_id: report.ticket_id,
      qr_payload: report.qr_payload,
    };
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

function buildCheckNode(chk) {
  const detailsNode =
    chk.details && Object.keys(chk.details).length
      ? el('details', null, el('summary', null, 'Details'), el('pre', null, JSON.stringify(chk.details, null, 2)))
      : null;

  return el(
    'div',
    { className: 'check-item' },
    el(
      'div',
      { className: 'check-head' },
      el(
        'div',
        null,
        el('span', { className: 'check-cat' }, chk.category),
        ' ',
        el('span', { className: typeBadgeClass(chk.check_type) }, chk.check_type || 'hardware'),
        ' ',
        el('span', { className: 'check-name' }, chk.name)
      ),
      el('span', { className: badgeClass(chk.status) }, chk.status)
    ),
    el('div', null, chk.summary),
    chk.recommendation ? el('div', { className: 'check-rec' }, 'Next: ', chk.recommendation) : null,
    detailsNode
  );
}

function renderReport(report) {
  currentReport = report;
  const body = document.getElementById('resultsBody');
  document.getElementById('speedBadge').textContent = report.duration_ms ? `Completed in ${report.duration_ms} ms` : '';

  const haltNode =
    report.halt_reasons && report.halt_reasons.length
      ? el(
          'div',
          { className: 'halt-banner' },
          el('strong', null, 'HALT CONDITIONS TRIGGERED'),
          el(
            'ul',
            null,
            report.halt_reasons.map((r) => el('li', null, r))
          )
        )
      : null;

  const lookingForNode = report.symptom_note
    ? el(
        'div',
        { className: 'looking-for-banner' },
        el('strong', { style: 'color:var(--star-gold);' }, 'LOOKING FOR (REPORTED FAILURE):'),
        ' ',
        report.symptom_note
      )
    : null;

  const allChecks = report.checks || [];
  const visibleChecks =
    currentFilter === 'all' ? allChecks : allChecks.filter((c) => (c.check_type || 'hardware') === currentFilter);

  const headerRow = el(
    'div',
    { style: 'display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px; margin-bottom:8px;' },
    el(
      'div',
      null,
      el('strong', null, 'Work Order:'),
      ' ',
      report.work_order || report.ticket_id,
      el('span', { style: 'color:var(--muted); font-size:0.8rem; margin-left:8px;' }, `Focus: ${(report.diagnosis_scope || 'both').toUpperCase()}`),
      el('span', { style: 'color:var(--muted); font-size:0.8rem; margin-left:8px;' }, `Conn: ${report.connection_type || 'usb'}`),
      el('span', { style: 'color:var(--muted); font-size:0.8rem; margin-left:8px;' }, `AI: ${report.ai_choice || 'ensemble'}`)
    ),
    el('span', { className: badgeClass(report.overall_status) }, report.overall_status)
  );

  const timelineNote = el(
    'div',
    {
      className: 'check-rec',
      style: 'margin-bottom:10px; border-left-color:var(--brand-red); background:rgba(193,56,58,0.08); color:var(--text);',
    },
    el('strong', null, 'NO CORRECTIONS UNTIL TIMELINE APPROVED'),
    ' · ',
    el('strong', null, 'Estimated Time to Fix:'),
    ' ',
    report.estimated_time_to_fix || 'Pending review'
  );

  const actionBar = el(
    'div',
    { className: 'action-bar' },
    el('button', { type: 'button', className: 'btn btn-primary btn-sm', onClick: runAiSummary }, 'AI Summary'),
    el('button', { type: 'button', className: 'btn btn-dark btn-sm', onClick: copyTechNotes }, 'Copy Tech Notes'),
    el('button', { type: 'button', className: 'btn btn-sm', onClick: previewPipelineSync }, 'Pipeline Sync'),
    el('button', { type: 'button', className: 'btn btn-sm', onClick: toggleAuditLog }, 'View Audit Log'),
    el('button', { type: 'button', className: 'btn btn-sm', onClick: () => window.print() }, 'Print Intake Sheet'),
    el('button', { type: 'button', className: 'btn btn-sm', onClick: downloadReportJson }, 'Download JSON')
  );

  const filterBar = el(
    'div',
    { className: 'filter-pills' },
    ['all', 'hardware', 'software', 'safety'].map((f) =>
      el(
        'button',
        {
          type: 'button',
          className: `filter-pill ${currentFilter === f ? 'active' : ''}`,
          onClick: () => setFilter(f),
        },
        f.toUpperCase()
      )
    )
  );

  const checkNodes = visibleChecks.length
    ? visibleChecks.map(buildCheckNode)
    : [el('div', { style: 'color:var(--muted);' }, 'No checks match this filter.')];

  body.replaceChildren(
    headerRow,
    ...(lookingForNode ? [lookingForNode] : []),
    timelineNote,
    actionBar,
    el('div', { id: 'aiSummarySlot' }),
    el('div', { id: 'auditDrawerSlot' }),
    el('div', { id: 'pipelineSlot' }),
    filterBar,
    ...(haltNode ? [haltNode] : []),
    ...checkNodes
  );

  const sugBox = document.getElementById('manualSuggestions');
  const suggestions = report.manual_suggestions || [];
  if (suggestions.length) {
    sugBox.replaceChildren(
      el('span', { style: 'font-size:0.76rem; color:var(--muted); align-self:center;' }, 'Auto-suggested:'),
      ...suggestions.map((s) =>
        el(
          'button',
          {
            type: 'button',
            className: 'suggest-chip',
            onClick: () => quickManualSearch(s.query, s.platform),
          },
          s.query
        )
      )
    );
  } else {
    sugBox.replaceChildren();
  }
}

async function runDiagnosis(targets) {
  const rawWo = document.getElementById('ticketInput').value.trim();
  if (!activeSession || (rawWo && rawWo !== activeSession.work_order && rawWo !== activeSession.qr_payload)) {
    if (!rawWo) {
      document.getElementById('woStepHint').replaceChildren(
        el('strong', { style: 'color:var(--brand-red);' }, 'Enter a Work Order # (or click Temp WO) first!')
      );
      document.getElementById('resultsBody').replaceChildren(
        el(
          'span',
          { style: 'color:var(--brand-red); font-weight:700;' },
          'Enter a Work Order # above (or click Temp WO), then click any platform card.'
        )
      );
      document.getElementById('ticketInput').focus();
      document.getElementById('ticketInput').scrollIntoView({ behavior: 'smooth', block: 'center' });
      return;
    }
    await lockWorkOrder();
    if (!activeSession) return;
  }
  const allBtns = document.querySelectorAll('.target-btn');
  allBtns.forEach((b) => b.classList.add('running'));
  document.getElementById('resultsBody').textContent = 'Running parallel read-only hardware & software triage...';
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
    const res = await sameOriginFetch('/api/triage', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const report = await res.json();
    if (!res.ok) {
      document.getElementById('resultsBody').replaceChildren(
        el('span', { style: 'color:var(--crit); font-weight:700;' }, report.detail || 'Triage error')
      );
      return;
    }
    await loadTicket(report.ticket_id, false);
    loadTickets();
    loadDbStats();
  } catch (e) {
    document.getElementById('resultsBody').replaceChildren(
      el('span', { style: 'color:var(--crit);' }, `Triage request failed: ${e}`)
    );
  } finally {
    allBtns.forEach((b) => b.classList.remove('running'));
  }
}

function buildWebResearchNode(data) {
  const wr = data.web_research;
  const agentName = data.specialist_agent || 'LA-Tech-Specialist';
  const osInfo = data.underlying_os ? ` · ${data.underlying_os}` : '';
  const hits = (wr && Array.isArray(wr.results)) ? wr.results : [];
  const links = hits.map((h) =>
    el(
      'div',
      { style: 'font-size:0.78rem; margin-top:4px;' },
      el('a', { href: safeHref(h.url), target: '_blank', rel: 'noopener noreferrer', style: 'color:var(--star-gold);' }, h.title || h.url),
      h.snippet ? ` — ${h.snippet}` : ''
    )
  );
  return el(
    'div',
    { className: 'ai-box' },
    el('strong', null, `Specialist Agent: ${agentName}`),
    osInfo,
    wr && wr.query
      ? el('div', { style: 'font-size:0.76rem; opacity:0.85; margin-top:4px;' }, `Live Web Research (${wr.source || 'web'}): "${wr.query}" — ${hits.length} source(s)`)
      : null,
    ...links
  );
}

async function runAiSummary() {
  if (!currentReport) return;
  const slot = document.getElementById('aiSummarySlot');
  const aiChoice = document.getElementById('aiChoiceSelect').value || currentReport.ai_choice || 'ensemble';
  if (aiChoice === 'none') {
    slot.replaceChildren(
      el(
        'div',
        { className: 'ai-box' },
        'AI Choice is set to ',
        el('strong', null, 'None (Deterministic Only)'),
        '. Pick an AI engine above to run an advisory brief.'
      )
    );
    return;
  }
  const querySuffix = aiChoice === 'ensemble' ? '' : '?engines=' + encodeURIComponent(aiChoice);
  slot.replaceChildren(el('div', { className: 'ai-box' }, `Running specialist live web research & AI brief (${aiChoice})...`));
  try {
    const safeTicket = sanitizeId(currentReport.ticket_id);
    const res = await sameOriginFetch(`/api/tickets/${safeTicket}/ai-summary${querySuffix}`, { method: 'POST' });
    const data = await res.json();
    if (!res.ok) {
      slot.replaceChildren(el('div', { className: 'ai-box' }, `AI Summary unavailable: ${data.detail || 'error'}`));
      return;
    }
    const researchNode = buildWebResearchNode(data);
    if (data.engines) {
      const panels = data.engines.map((entry) => {
        const head = entry.ok
          ? el('strong', { style: 'color:#34A853' }, `✔ ${entry.engine} — ${entry.model} (${entry.elapsed_ms} ms)`)
          : el('strong', { style: 'color:#C1383A' }, `✘ ${entry.engine} — ${String(entry.error || 'unavailable')}`);
        return el('div', { className: 'ai-box' }, head, entry.ok ? `\n\n${entry.summary}` : '');
      });
      slot.replaceChildren(
        researchNode,
        el(
          'div',
          { className: 'ai-box' },
          el('strong', null, 'AI Triage Ensemble'),
          ` — engines answered: ${(data.ok_engines || []).join(', ') || 'none'}`
        ),
        ...panels
      );
    } else {
      slot.replaceChildren(
        researchNode,
        el(
          'div',
          { className: 'ai-box' },
          el('strong', null, `${data.engine || 'Ollama'} AI Bench Brief (${data.model})`),
          `\n\n${data.summary}`
        )
      );
    }
  } catch (e) {
    slot.replaceChildren(el('div', { className: 'ai-box' }, `AI Summary request failed: ${e}`));
  }
}

async function copyTechNotes() {
  if (!currentReport) return;
  let notes = currentReport.pipeline_payload && currentReport.pipeline_payload.tech_notes;
  if (!notes) {
    const safeTicket = sanitizeId(currentReport.ticket_id);
    const res = await sameOriginFetch(`/api/tickets/${safeTicket}/pipeline-sync`, { method: 'POST' });
    const data = await res.json();
    notes = data.payload && data.payload.tech_notes;
  }
  if (notes && navigator.clipboard) {
    await navigator.clipboard.writeText(notes);
    document.getElementById('pipelineSlot').replaceChildren(
      el(
        'div',
        { className: 'check-rec' },
        'Copied formatted technician diagnosis notes to clipboard — ready to paste into the company pipeline.'
      )
    );
  }
}

async function previewPipelineSync() {
  if (!currentReport) return;
  const slot = document.getElementById('pipelineSlot');
  const safeTicket = sanitizeId(currentReport.ticket_id);
  const res = await sameOriginFetch(`/api/tickets/${safeTicket}/pipeline-sync`, { method: 'POST' });
  const data = await res.json();
  slot.replaceChildren(
    el(
      'div',
      { className: 'drawer-box' },
      el('strong', null, `Company Pipeline Sync (${data.provider})`),
      `\nStatus: ${data.note}\n\n${JSON.stringify(data.payload, null, 2)}`
    )
  );
}

async function toggleAuditLog() {
  if (!currentReport) return;
  const slot = document.getElementById('auditDrawerSlot');
  if (slot.childNodes.length) {
    slot.replaceChildren();
    return;
  }
  const safeTicket = sanitizeId(currentReport.ticket_id);
  const res = await sameOriginFetch(`/api/tickets/${safeTicket}/audit`);
  const entries = await res.json();
  const rows = (Array.isArray(entries) ? entries : [])
    .map(
      (e) =>
        `${e.timestamp_utc} | ${e.category} | ${e.action} | ${(e.command || []).join(' ') || e.target_path || e.note || '-'} | sha256=${(e.sha256 || '-').slice(0, 12)}`
    )
    .join('\n');
  slot.replaceChildren(
    el(
      'div',
      { className: 'drawer-box' },
      el('strong', null, `Immutable Audit Log (${entries.length || 0} entries)`),
      `\n${rows}`
    )
  );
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
  body.textContent = 'Pulling hardware replacement manuals...';
  try {
    const path = `/api/manuals/search?q=${encodeURIComponent(q)}${platform ? '&platform=' + encodeURIComponent(platform) : ''}`;
    const res = await sameOriginFetch(path);
    const data = await res.json();

    const localNodes = (data.local_manuals || []).map((m) =>
      el(
        'div',
        { className: 'manual-card' },
        el('strong', null, '[LOCAL PDF]'),
        ' ',
        el('a', { href: safeHref(m.url), target: '_blank', rel: 'noopener noreferrer' }, m.filename)
      )
    );

    const guideNodes = (data.ifixit_guides || []).map((g) =>
      el(
        'div',
        { className: 'manual-card' },
        el(
          'div',
          { style: 'display:flex; justify-content:space-between; gap:8px; align-items:center;' },
          el('a', { href: safeHref(g.url), target: '_blank', rel: 'noopener noreferrer' }, g.title),
          g.guide_id
            ? el('button', { type: 'button', className: 'btn btn-sm', onClick: () => openIfixitGuide(g.guide_id) }, 'View Steps')
            : null
        ),
        g.summary
          ? el('div', { style: 'font-size:0.78rem; color:var(--muted); margin-top:4px;' }, g.summary)
          : null
      )
    );

    const oemNodes = (data.oem_links || []).map((l) =>
      el(
        'div',
        { className: 'manual-card' },
        el('strong', null, `${l.source}:`),
        ' ',
        el('a', { href: safeHref(l.url), target: '_blank', rel: 'noopener noreferrer' }, l.title)
      )
    );

    body.replaceChildren(
      el(
        'div',
        { style: 'font-size:0.78rem; color:var(--muted); margin-bottom:8px;' },
        'Resolved query: ',
        el('strong', null, data.normalized_query),
        ` · iFixit source: ${data.source_status}`
      ),
      ...localNodes,
      ...guideNodes,
      ...oemNodes
    );
  } catch (e) {
    body.replaceChildren(el('span', { style: 'color:var(--crit);' }, `Manual lookup failed: ${e}`));
  }
}

async function openIfixitGuide(guideId) {
  const box = document.getElementById('guideDetailBox');
  box.style.display = 'block';
  box.replaceChildren(el('div', { className: 'drawer-box' }, 'Loading step-by-step hardware replacement guide...'));
  try {
    const safeGuide = sanitizeId(guideId);
    const res = await sameOriginFetch(`/api/manuals/ifixit/${safeGuide}`);
    const g = await res.json();
    if (!res.ok) {
      box.replaceChildren(el('div', { className: 'drawer-box' }, g.detail || 'Guide unavailable'));
      return;
    }
    const stepsText = (g.steps || [])
      .map((s) => `Step ${s.number}: ${s.title}\n` + (s.instructions || []).map((i) => `  - ${i}`).join('\n'))
      .join('\n\n');
    box.replaceChildren(
      el(
        'div',
        { className: 'drawer-box' },
        el('strong', null, g.title),
        ` (${g.difficulty} · ${g.time_required})\nTools: ${(g.tools || []).join(', ') || 'See guide'}\nParts: ${(g.parts || []).join(', ') || 'See guide'}\nLink: ${g.url}\n\n${stepsText}`
      )
    );
  } catch (e) {
    box.replaceChildren(el('div', { className: 'drawer-box' }, `Failed to load guide: ${e}`));
  }
}

async function logoutSession() {
  try {
    await sameOriginFetch('/api/auth/logout', { method: 'POST' });
  } finally {
    window.location.assign('/login');
  }
}

Object.assign(window, {
  appendSymptom,
  fillTempWorkOrder,
  lockWorkOrder,
  logoutSession,
  resetWorkOrder,
  runDiagnosis,
  searchManuals,
});

loadHealth();
loadDbStats();
loadTickets();

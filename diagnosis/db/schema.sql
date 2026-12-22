-- LA Tech // PS5Guys Standalone Shop Bench SQL Schema (SQLite / ANSI-compatible)

CREATE TABLE IF NOT EXISTS work_orders (
    work_order TEXT PRIMARY KEY,
    ticket_id TEXT NOT NULL,
    qr_payload TEXT,
    pipeline_status TEXT NOT NULL DEFAULT 'local_intake_only',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS triage_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    work_order TEXT NOT NULL REFERENCES work_orders(work_order),
    ticket_id TEXT NOT NULL,
    categories TEXT NOT NULL,
    diagnosis_scope TEXT NOT NULL DEFAULT 'both',
    connection_type TEXT NOT NULL DEFAULT 'usb',
    ai_choice TEXT NOT NULL DEFAULT 'ensemble',
    symptom_note TEXT,
    overall_status TEXT NOT NULL,
    repair_gate_status TEXT NOT NULL,
    estimated_time_to_fix TEXT NOT NULL,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    started_at TEXT NOT NULL,
    finished_at TEXT NOT NULL,
    report_path TEXT,
    audit_log_path TEXT
);

CREATE TABLE IF NOT EXISTS diagnostic_checks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES triage_runs(id),
    category TEXT NOT NULL,
    check_type TEXT NOT NULL DEFAULT 'hardware',
    name TEXT NOT NULL,
    status TEXT NOT NULL,
    summary TEXT NOT NULL,
    recommendation TEXT,
    details_json TEXT
);

CREATE TABLE IF NOT EXISTS ai_briefs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    work_order TEXT NOT NULL REFERENCES work_orders(work_order),
    run_id INTEGER REFERENCES triage_runs(id),
    engine TEXT NOT NULL,
    model TEXT,
    summary TEXT NOT NULL,
    elapsed_ms INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp_utc TEXT NOT NULL,
    work_order TEXT NOT NULL,
    ticket_id TEXT NOT NULL,
    category TEXT NOT NULL,
    action TEXT NOT NULL,
    command_json TEXT,
    target_path TEXT,
    exit_code INTEGER,
    sha256 TEXT,
    blocked INTEGER NOT NULL DEFAULT 0,
    note TEXT
);

CREATE INDEX IF NOT EXISTS idx_triage_runs_wo ON triage_runs(work_order, finished_at DESC);
CREATE INDEX IF NOT EXISTS idx_triage_runs_status ON triage_runs(overall_status);
CREATE INDEX IF NOT EXISTS idx_checks_run ON diagnostic_checks(run_id, category);
CREATE INDEX IF NOT EXISTS idx_ai_briefs_wo ON ai_briefs(work_order, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_audit_wo ON audit_events(work_order, timestamp_utc DESC);

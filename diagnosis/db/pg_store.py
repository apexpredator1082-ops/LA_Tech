"""Append-only PostgreSQL store for LA Tech work orders, triage runs, and AI briefs.

Mirrors the SQLite store (db/store.py) schema and API on PostgreSQL.
Connection comes from LA_TECH_PG_DSN (shop default port 5199):
    postgresql://la_tech_app:<password>@<host>:5199/la_tech
The port always comes from the DSN — nothing is hardcoded.
Falls back to the SQLite store when psycopg is missing or unreachable.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from diagnosis.core.models import TriageReport, utc_now_iso

# Shop-designated defaults (LA Tech convention):
#   bench UI  -> 9110   (LA_TECH_PORT)
#   postgres  -> 5199   (LA_TECH_PG_DSN port)
# These are documentation-only; actual values always come from config/env/DSN.
DEFAULT_PG_PORT = 5199

PG_SCHEMA = """
CREATE TABLE IF NOT EXISTS work_orders (
    work_order TEXT PRIMARY KEY,
    ticket_id TEXT NOT NULL,
    qr_payload TEXT,
    pipeline_status TEXT NOT NULL DEFAULT 'local_intake_only',
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS triage_runs (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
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
    started_at TIMESTAMPTZ NOT NULL,
    finished_at TIMESTAMPTZ NOT NULL,
    report_path TEXT,
    audit_log_path TEXT
);

CREATE TABLE IF NOT EXISTS diagnostic_checks (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id BIGINT NOT NULL REFERENCES triage_runs(id),
    category TEXT NOT NULL,
    check_type TEXT NOT NULL DEFAULT 'hardware',
    name TEXT NOT NULL,
    status TEXT NOT NULL,
    summary TEXT NOT NULL,
    recommendation TEXT,
    details_json TEXT
);

CREATE TABLE IF NOT EXISTS ai_briefs (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    work_order TEXT NOT NULL REFERENCES work_orders(work_order),
    run_id BIGINT REFERENCES triage_runs(id),
    engine TEXT NOT NULL,
    model TEXT,
    summary TEXT NOT NULL,
    elapsed_ms INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_triage_runs_wo ON triage_runs(work_order, finished_at DESC);
CREATE INDEX IF NOT EXISTS idx_triage_runs_status ON triage_runs(overall_status);
CREATE INDEX IF NOT EXISTS idx_checks_run ON diagnostic_checks(run_id, category);
CREATE INDEX IF NOT EXISTS idx_ai_briefs_wo ON ai_briefs(work_order, created_at DESC);
"""


class PostgresDB:
    """Append-only PostgreSQL store mirroring DiagnosisDB (SQLite) semantics."""

    def __init__(self, dsn: str) -> None:
        import psycopg

        self.dsn = dsn
        self._lock = threading.Lock()
        self._pg = psycopg
        # Verify connectivity + schema up front (fail fast, unlike lazy SQLite).
        with self._connect() as conn:
            conn.execute(PG_SCHEMA)

    def _connect(self):
        return self._pg.connect(self.dsn)

    @property
    def host_port(self) -> str:
        u = urlparse(self.dsn)
        return f"{u.hostname or 'localhost'}:{u.port or DEFAULT_PG_PORT}"

    def save_triage_report(self, report: TriageReport) -> int:
        """Upsert work_order and insert triage_run + diagnostic_checks. Returns run_id."""
        now = report.finished_at or utc_now_iso()
        cats_csv = ", ".join(report.categories)
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO work_orders (work_order, ticket_id, qr_payload, pipeline_status, created_at, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (work_order) DO UPDATE SET
                    ticket_id = EXCLUDED.ticket_id,
                    qr_payload = COALESCE(EXCLUDED.qr_payload, work_orders.qr_payload),
                    pipeline_status = EXCLUDED.pipeline_status,
                    updated_at = EXCLUDED.updated_at
                """,
                (
                    report.work_order,
                    report.ticket_id,
                    report.qr_payload,
                    report.pipeline_status,
                    report.started_at,
                    now,
                ),
            )
            cur = conn.execute(
                """
                INSERT INTO triage_runs (
                    work_order, ticket_id, categories, diagnosis_scope, connection_type,
                    ai_choice, symptom_note, overall_status, repair_gate_status,
                    estimated_time_to_fix, duration_ms, started_at, finished_at,
                    report_path, audit_log_path
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    report.work_order,
                    report.ticket_id,
                    cats_csv,
                    report.diagnosis_scope,
                    report.connection_type,
                    report.ai_choice,
                    report.symptom_note,
                    report.overall_status.value,
                    report.repair_gate_status,
                    report.estimated_time_to_fix,
                    report.duration_ms,
                    report.started_at,
                    now,
                    report.report_path,
                    report.audit_log_path,
                ),
            )
            run_id = int(cur.fetchone()[0])
            for chk in report.checks:
                conn.execute(
                    """
                    INSERT INTO diagnostic_checks (
                        run_id, category, check_type, name, status, summary, recommendation, details_json
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        run_id,
                        chk.category,
                        chk.check_type,
                        chk.name,
                        chk.status.value,
                        chk.summary,
                        chk.recommendation,
                        json.dumps(chk.details) if chk.details else None,
                    ),
                )
            return run_id

    def save_ai_brief(
        self,
        work_order: str,
        engine: str,
        model: str | None,
        summary: str,
        elapsed_ms: int = 0,
    ) -> None:
        """Persist an AI advisory brief linked to the latest run for the work order."""
        now = utc_now_iso()
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT id FROM triage_runs WHERE work_order = %s ORDER BY id DESC LIMIT 1",
                (work_order,),
            ).fetchone()
            run_id = int(row[0]) if row else None
            conn.execute(
                """
                INSERT INTO ai_briefs (work_order, run_id, engine, model, summary, elapsed_ms, created_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (work_order, run_id, engine, model, summary, elapsed_ms, now),
            )

    def search_work_orders(
        self,
        query: str = "",
        status: str | None = None,
        platform: str | None = None,
        limit: int = 30,
    ) -> list[dict[str, Any]]:
        """Query latest triage run per work order with optional text/status/platform filters."""
        clauses: list[str] = []
        params: list[Any] = []
        q = query.strip()
        if q:
            like = f"%{q}%"
            clauses.append(
                "(r.work_order LIKE %s OR r.symptom_note LIKE %s OR r.categories LIKE %s OR r.connection_type LIKE %s)"
            )
            params.extend([like, like, like, like])
        if status and status.strip().lower() != "all":
            clauses.append("r.overall_status = %s")
            params.append(status.strip().lower())
        if platform and platform.strip().lower() != "all":
            clauses.append("r.categories LIKE %s")
            params.append(f"%{platform.strip().lower()}%")

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
            SELECT r.work_order, r.ticket_id, r.categories, r.diagnosis_scope, r.connection_type,
                   r.ai_choice, r.symptom_note, r.overall_status, r.estimated_time_to_fix,
                   r.duration_ms, r.started_at::text AS started_at, r.finished_at::text AS finished_at
            FROM triage_runs r
            INNER JOIN (
                SELECT work_order, MAX(id) AS max_id
                FROM triage_runs
                GROUP BY work_order
            ) latest ON latest.max_id = r.id
            {where_sql}
            ORDER BY r.id DESC
            LIMIT %s
        """
        params.append(limit)
        with self._lock, self._connect() as conn:
            cur = conn.execute(sql, params)
            cols = [d[0] for d in cur.description]
            rows = cur.fetchall()
            return [dict(zip(cols, row)) for row in rows]

    def get_stats(self) -> dict[str, Any]:
        """Return bench summary counts from PostgreSQL."""
        with self._lock, self._connect() as conn:
            wo_count = int(conn.execute("SELECT COUNT(*) FROM work_orders").fetchone()[0])
            run_count = int(conn.execute("SELECT COUNT(*) FROM triage_runs").fetchone()[0])
            status_rows = conn.execute(
                "SELECT overall_status, COUNT(*) FROM triage_runs GROUP BY overall_status"
            ).fetchall()
            by_status = {str(r[0]): int(r[1]) for r in status_rows}
        return {
            "db_path": f"postgresql://{self.host_port}/la_tech",
            "work_orders_total": wo_count,
            "triage_runs_total": run_count,
            "runs_by_status": by_status,
        }

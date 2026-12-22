"""Thread-safe standalone SQLite store for LA Tech work orders, triage runs, and AI briefs."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from pathlib import Path
from typing import Any

from diagnosis.core.audit import DEFAULT_LOGS_DIR
from diagnosis.core.models import TriageReport, utc_now_iso

SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"


class DiagnosisDB:
    """Append-only SQLite store backed by schema.sql (WAL mode, parameterized queries only)."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_schema(self) -> None:
        ddl = SCHEMA_PATH.read_text(encoding="utf-8")
        with self._lock, self._connect() as conn:
            conn.executescript(ddl)
        # Customer PII (symptom notes, serials) lives here; restrict to owner on multi-user hosts.
        try:
            os.chmod(self.db_path, 0o600)
            for suffix in ("-wal", "-shm"):
                side = Path(str(self.db_path) + suffix)
                if side.exists():
                    os.chmod(side, 0o600)
        except OSError:
            pass

    def save_triage_report(self, report: TriageReport) -> int:
        """Upsert work_order and insert triage_run + diagnostic_checks. Returns run_id."""
        now = report.finished_at or utc_now_iso()
        cats_csv = ", ".join(report.categories)
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO work_orders (work_order, ticket_id, qr_payload, pipeline_status, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(work_order) DO UPDATE SET
                    ticket_id = excluded.ticket_id,
                    qr_payload = COALESCE(excluded.qr_payload, work_orders.qr_payload),
                    pipeline_status = excluded.pipeline_status,
                    updated_at = excluded.updated_at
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
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
            run_id = int(cur.lastrowid or 0)
            for chk in report.checks:
                conn.execute(
                    """
                    INSERT INTO diagnostic_checks (
                        run_id, category, check_type, name, status, summary, recommendation, details_json
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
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
        """Persist an AI advisory brief linked to the work order."""
        now = utc_now_iso()
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT id FROM triage_runs WHERE work_order = ? ORDER BY id DESC LIMIT 1",
                (work_order,),
            ).fetchone()
            run_id = int(row["id"]) if row else None
            conn.execute(
                """
                INSERT INTO ai_briefs (work_order, run_id, engine, model, summary, elapsed_ms, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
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
            clauses.append("(r.work_order LIKE ? OR r.symptom_note LIKE ? OR r.categories LIKE ? OR r.connection_type LIKE ?)")
            params.extend([like, like, like, like])
        if status and status.strip().lower() != "all":
            clauses.append("r.overall_status = ?")
            params.append(status.strip().lower())
        if platform and platform.strip().lower() != "all":
            clauses.append("r.categories LIKE ?")
            params.append(f"%{platform.strip().lower()}%")

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
            SELECT r.work_order, r.ticket_id, r.categories, r.diagnosis_scope, r.connection_type,
                   r.ai_choice, r.symptom_note, r.overall_status, r.estimated_time_to_fix,
                   r.duration_ms, r.started_at, r.finished_at
            FROM triage_runs r
            INNER JOIN (
                SELECT work_order, MAX(id) AS max_id
                FROM triage_runs
                GROUP BY work_order
            ) latest ON latest.max_id = r.id
            {where_sql}
            ORDER BY r.id DESC
            LIMIT ?
        """
        params.append(limit)
        with self._lock, self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [dict(row) for row in rows]

    def get_stats(self) -> dict[str, Any]:
        """Return bench summary counts from the local SQLite database."""
        with self._lock, self._connect() as conn:
            wo_count = int(conn.execute("SELECT COUNT(*) FROM work_orders").fetchone()[0])
            run_count = int(conn.execute("SELECT COUNT(*) FROM triage_runs").fetchone()[0])
            status_rows = conn.execute(
                "SELECT overall_status, COUNT(*) AS cnt FROM triage_runs GROUP BY overall_status"
            ).fetchall()
            by_status = {str(r["overall_status"]): int(r["cnt"]) for r in status_rows}
        return {
            "db_path": str(self.db_path),
            "work_orders_total": wo_count,
            "triage_runs_total": run_count,
            "runs_by_status": by_status,
        }


_DB_CACHE: dict[Path, "DiagnosisDB"] = {}
_DB_CACHE_LOCK = threading.Lock()
_PG_DB: Any = None
_PG_TRIED = False


def _get_pg_db(dsn: str) -> "PostgresDB | None":
    """Return a cached PostgresDB if the DSN is set and reachable, else None."""
    global _PG_DB, _PG_TRIED
    if _PG_DB is not None:
        return _PG_DB
    if _PG_TRIED:
        return None
    _PG_TRIED = True
    try:
        from diagnosis.db.pg_store import PostgresDB

        _PG_DB = PostgresDB(dsn)  # validates connectivity + schema up front
        return _PG_DB
    except Exception as exc:
        import sys

        print(
            f"[la-tech] PostgreSQL store unavailable ({type(exc).__name__}: {exc}); "
            "falling back to SQLite.",
            file=sys.stderr,
        )
        return None


def get_db(logs_dir: Path | None = None) -> "DiagnosisDB | PostgresDB":
    """Return the configured store: PostgreSQL when LA_TECH_PG_DSN is set and
    reachable, otherwise the local SQLite store (one cached instance per path).

    PostgreSQL wins when configured — the shop-designated DSN (port 5199) is the
    bench's primary work-order database; SQLite remains the zero-config fallback.
    """
    try:
        from diagnosis.core.config import get_settings

        dsn = get_settings().pg_dsn
    except Exception:
        dsn = ""
    if dsn:
        pg = _get_pg_db(dsn)
        if pg is not None:
            return pg
    return _get_sqlite_db(logs_dir)


def _get_sqlite_db(logs_dir: Path | None = None) -> DiagnosisDB:
    """Cached SQLite store instance per resolved db_path."""
    base = Path(logs_dir).resolve() if logs_dir is not None else DEFAULT_LOGS_DIR
    db_path = base / "la_tech.db"
    with _DB_CACHE_LOCK:
        existing = _DB_CACHE.get(db_path)
        if existing is None:
            existing = DiagnosisDB(db_path)
            _DB_CACHE[db_path] = existing
        return existing

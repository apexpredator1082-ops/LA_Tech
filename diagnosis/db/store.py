"""PostgreSQL-only work-order store accessor for LA Tech (port 5199)."""

from __future__ import annotations

from pathlib import Path

from diagnosis.db.pg_store import PostgresDB

_PG_DB: PostgresDB | None = None


def _get_pg_db(dsn: str) -> PostgresDB:
    """Return a cached PostgresDB. Validates connectivity + schema at construction."""
    global _PG_DB
    if _PG_DB is None:
        _PG_DB = PostgresDB(dsn)
    return _PG_DB


def get_db(logs_dir: Path | None = None) -> PostgresDB:
    """Return the LA Tech PostgreSQL store (`LA_TECH_PG_DSN`, designated port 5199).

    Fails loudly if `LA_TECH_PG_DSN` is unset or PostgreSQL is unreachable —
    no SQLite or silent fallback exists.
    """
    _ = logs_dir
    from diagnosis.core.config import get_settings

    dsn = get_settings().pg_dsn
    if not dsn:
        raise RuntimeError(
            "LA_TECH_PG_DSN is required — LA Tech uses PostgreSQL (port 5199) exclusively."
        )
    return _get_pg_db(dsn)


def reset_db_cache() -> None:
    """Reset the cached PostgresDB handle (used by tests)."""
    global _PG_DB
    _PG_DB = None


__all__ = ["PostgresDB", "get_db", "reset_db_cache"]

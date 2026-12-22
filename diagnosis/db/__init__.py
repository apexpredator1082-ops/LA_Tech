"""LA Tech PostgreSQL database layer (shop-designated port 5199)."""

from diagnosis.db.pg_store import PostgresDB
from diagnosis.db.store import get_db

__all__ = ["PostgresDB", "get_db"]

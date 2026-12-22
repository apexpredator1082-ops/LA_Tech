# LA Tech Subagent Playbook — SQLite Database Layer

- **Parent Protocol:** `../../AGENT.md`
- **Scope:** `diagnosis/db/` — standalone zero-dependency SQLite SQL database (`schema.sql`, `store.py`) indexing work orders, triage runs, diagnostic checks, AI briefs, and audit events at `diagnosis/logs/la_tech.db`.
- **Compliance:** STRICT (Append-Only & Zero-Destruction Mandate).

## Guardrails
1. Use parameterized SQL queries exclusively (`?` placeholders) — never string-interpolate user input into SQL.
2. Only `INSERT` / `UPSERT` intake records — never run `DROP TABLE`, `TRUNCATE`, or broad `DELETE` against production shop databases.
3. Keep `*.db`, `*.db-wal`, and `*.db-shm` gitignored so customer work-order data is never committed.
4. Keep `schema.sql` ANSI-SQL compatible for clean future migration to PostgreSQL if centralized across shops.

# LA Tech // PS5Guys Bench Database — AGENT.md (STRICT)

This directory holds the **PostgreSQL work-order database** layer. Strictly
append-only for triage data: never UPDATE or DELETE triage history.

## Mandates

1. **PostgreSQL exclusively (port 5199).** `db/store.py:get_db()` returns the
   PostgreSQL store (`pg_store.py`) configured via `LA_TECH_PG_DSN` (e.g.
   `postgresql://latech:<pw>@<host>:5199/la_tech`). **If `LA_TECH_PG_DSN` is
   unset or PostgreSQL is unreachable, `get_db()` raises loudly — no SQLite
   fallback exists.**
2. **Parameterized queries only.** Static SQL with `%s` placeholders — never
   f-string or concatenate user input into SQL.
3. **Single source of truth:** `PG_SCHEMA` in `pg_store.py` defines all tables
   (`work_orders`, `triage_runs`, `diagnostic_checks`, `ai_briefs`).
4. **No secrets in this layer.** Credentials arrive via `LA_TECH_PG_DSN` from
   `.env` (gitignored). Never hardcode passwords here.
5. **UI/CLI/runner call `get_db()` only** — they must not construct stores
   directly.

## Port conventions (shop-designated)

| Service     | Port | Env var          |
|-------------|------|------------------|
| Bench UI    | 9110 | `LA_TECH_PORT`   |
| PostgreSQL  | 5199 | `LA_TECH_PG_DSN` |

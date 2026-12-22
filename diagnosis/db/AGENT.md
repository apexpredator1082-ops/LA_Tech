# LA Tech // PS5Guys Bench Database — AGENT.md (STRICT)

This directory holds the **standalone bench work-order database** layer. Strictly
append-only for triage data: never UPDATE or DELETE triage history.

## Mandates

1. **PostgreSQL primary, SQLite only when unconfigured.** When `LA_TECH_PG_DSN`
   is set (shop convention: port **5199** — e.g.
   `postgresql://la_tech_app:<pw>@<host>:5199/la_tech`), `db/store.py:get_db()`
   returns the PostgreSQL store (`pg_store.py`). It is the only store used —
   **if it is unreachable, get_db raises loudly; there is NO silent fallback to
   SQLite.** SQLite (`la_tech.db`, perms `0600`) is used only when the DSN is
   unset/blank (dev boxes without pg). Both stores implement the identical
   interface: `save_triage_report`, `save_ai_brief`, `search_work_orders`,
   `get_stats`. Never add code that quietly switches backends on failure.
2. **Parameterized queries only.** `%s` (pg) / `?` (sqlite) placeholders — never
   f-string or concatenate user input into SQL.
3. **Schema drift:** `schema.sql` (SQLite) and `PG_SCHEMA` (pg_store.py) must
   stay column-compatible. Add new columns to BOTH or neither.
4. **No secrets in this layer.** Credentials arrive via `LA_TECH_PG_DSN` from
   `.env` (gitignored). Never hardcode passwords here.
5. **UI/CLI/runner call `get_db()` only** — they must not import pg_store or
   construct stores directly.

## Port conventions (shop-designated, avoid conflicts on any box)

| Service     | Port | Env var          |
|-------------|------|------------------|
| Bench UI    | 9110 | `LA_TECH_PORT`   |
| PostgreSQL  | 5199 | `LA_TECH_PG_DSN` |

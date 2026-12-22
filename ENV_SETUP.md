# LA Tech `.env` Drop & Per-Device Setup Guide

Quick reference for restoring `latech.env` from Google Drive onto any bench node
without leaking secrets into Git.

---

## 1. Where to Drop the File (Exact Path)

Download `latech.env` from Google Drive and place it at the **root of the
`LA_Tech` repo**, renamed to **`.env`** (leading dot), with owner-only
permissions:

```bash
# Linux bench or MacBook (from inside the cloned LA_Tech folder):
cp ~/Downloads/latech.env ~/LA_Tech/.env
chmod 600 ~/LA_Tech/.env
```

- `.env` is **gitignored** — never `git add -f .env` and never paste keys into
  tracked files (`LA_Tech` is public while scanned).
- Every script (`install.sh`, `install.apple.sh`, `docker compose`,
  `scripts/sync_mcp_configs.py`, `scripts/tsnet_connect.sh`) reads automatically
  from `~/LA_Tech/.env`.

---

## 2. Which Lines Change Per Machine

Your Google Drive master (`latech.env`) is pre-configured for the **Shop Linux
Bench (`100.110.82.91`)**. On other devices, only adjust these **5 lines**:

| Variable | Shop Linux Bench (Default in Drive) | Shop MacBook Bench | Personal Dev VPS |
|---|---|---|---|
| `LA_TECH_HOST` | `100.110.82.91` | `127.0.0.1` *(or MacBook Tailscale IP)* | `100.110.82.53` |
| `LA_TECH_BIND_IP` | `100.110.82.91` | `127.0.0.1` *(or MacBook Tailscale IP)* | `100.110.82.53` |
| `LA_TECH_PG_BIND_IP` | `100.110.82.91` | `127.0.0.1` | `100.110.82.53` |
| `TAILSCALE_HOSTNAME` | `la-tech-workbench` | `la-tech-macbook` | `la-tech-dev` |
| `LA_TECH_PG_DSN` | `...@100.110.82.91:5199/la_tech` | `...@127.0.0.1:5199/la_tech` *(or `.91` if sharing shop PG)* | `...@100.110.82.53:5199/la_tech` |

> **Security rule:** Always pin `LA_TECH_BIND_IP` and `LA_TECH_PG_BIND_IP` to a
> Tailscale IP or `127.0.0.1` — **never** leave them blank / `0.0.0.0` on any
> public-facing machine.

---

## 3. What Each Group of Variables Powers

- **Web UI Sign-In Gate (fail-closed by default):**
  - `LA_TECH_UI_USER` + `LA_TECH_UI_PASSWORD` → required to sign in at `/login`.
  - `LA_TECH_AUTH_TOKEN` → 256-bit SHA-256 bearer token for non-browser `/mcp`
    and automated API clients (`Authorization: Bearer <token>`).
- **PostgreSQL Work-Order Store (sole database, port `5199`):**
  - `LA_TECH_PG_USER`, `LA_TECH_PG_PASSWORD`, `LA_TECH_PG_DSN` → must match the
    PostgreSQL role password. If you ever rotate `LA_TECH_PG_PASSWORD` on an
    existing volume, update the DB role too:
    ```bash
    docker exec la_tech_pg psql -U latech -d la_tech -p 5199 -c "ALTER ROLE latech WITH PASSWORD '<NEW_PW>';"
    ```
- **Ollama AI + Live Web Research:**
  - `OLLAMA_BASE_URL`, `OLLAMA_API_KEY`, `OLLAMA_MODEL` → drives both specialist
    triage briefs and PII-scrubbed live web research (`ollama.com/api/web_search`).
- **Tailscale Mesh:**
  - `TAILSCALE_AUTH_KEY`, `TAILSCALE_TAILNET`, `TAILSCALE_HOSTNAME`,
    `TAILSCALE_EXPECTED_IP` → used by `./install.sh` and `scripts/tsnet_connect.sh --join`.
- **MCP Sync (auto-populated by `install.sh` / `install.apple.sh`):**
  - `WOLF_MCP_BEARER_TOKEN`, `CODACY_ACCOUNT_TOKEN` → written automatically into
    Antigravity (`~/.gemini/config/mcp_config.json`) and VS Code MCP configs by
    `scripts/sync_mcp_configs.py`.
- **IONOS Domain API (`latech-repairs.com`):**
  - `IONOS_PUBLIC_PREFIX`, `IONOS_API_KEY` → kept in `.env` for registrar CLI
    checks only (domain forwarding is configured in the IONOS dashboard).

---

## 4. Exact Restore Sequence (Zero Guesswork)

### On the Shop Linux Bench
```bash
git clone https://github.com/apexpredator1082-ops/LA_Tech.git
cd LA_Tech
cp ~/Downloads/latech.env .env && chmod 600 .env
./install.sh
```

### On the Shop MacBook
```bash
git clone https://github.com/apexpredator1082-ops/LA_Tech.git
cd LA_Tech
cp ~/Downloads/latech.env .env && chmod 600 .env
# Edit the 5 host/IP lines in .env for MacBook (see Section 2), then:
./install.apple.sh
```

### After Editing `.env` Later
Whenever you change a value in `.env`, recreate the app container so it loads
the new environment:
```bash
docker compose up -d --force-recreate --no-deps app
```

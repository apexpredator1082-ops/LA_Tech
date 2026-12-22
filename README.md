# LA Tech // PS5Guys — Automated Bench Diagnosis Console (PoC)

> **Why this exists:** Diagnosis is the shop's #1 bottleneck. Shops don't get paid for diagnosis — every minute a skilled repair tech is pulled off a billable repair to triage a device, and every hour waiting on customer approval, cuts directly into margin. This console is the **Proof of Concept (PoC)** for automating intake-to-diagnosis and paving the way for a **dedicated shop AI diagnosis server** — turning device plug-in into an instant, repeatable read-only hardware/software triage, AI technician brief, and copy-ready customer approval scope without pulling repair techs off the bench.

Standalone, strictly **read-only** bench intake & diagnostic console for **iOS (iPhone/iPad), macOS, Android, Samsung (Galaxy/Knox), PC, PS4, PS5, Nintendo Switch, Oculus/Meta Quest VR, Steam Deck, Xbox, and Data Recovery** — governed by [AGENT.md](AGENT.md) and scoped `AGENT.md` playbooks in every subdirectory.

**Port conventions (shop-designated):** Bench UI `9110` · PostgreSQL `5199` · Ollama `11434`.

## Shop Node Quickstart (Debian Trixie / Cinnamon)

```bash
git clone https://github.com/apexpredator1082-ops/LA_Tech.git
cd LA_Tech
./install.sh
```

`./install.sh` is a full HITL-compliant shop-node bootstrap (prompts before any `sudo` step, or pass `--yes-sudo` to explicitly authorize):
1. Installs all read-only bench hardware/USB diagnostic tools (`usbutils`, `libimobiledevice-utils`, `usbmuxd`, `android-tools-adb`, `android-tools-fastboot`, `smartmontools`, `gddrescue`, `dmidecode`, `screen`) and enables `usbmuxd`.
2. Installs **Docker Engine + Docker Compose plugin** and **Docker Desktop for Linux** (for MCP Toolkit / MCP services).
3. Installs **Tailscale** and joins the work node to your tailnet via `scripts/tsnet_connect.sh --join` when `TAILSCALE_AUTH_KEY` is set in `.env`.
4. Creates/updates the `la-tech` conda env (or `.venv` fallback), installs Python dependencies, generates a strong `LA_TECH_PG_PASSWORD` in `.env`, and runs offline `pytest`.
5. Syncs the **Wolf Logic + Codacy MCP servers** (`alexandria`, `alexandria-embed`, `wolf-bot`, `wolf-hunt`, `wolf-whop`, `codacy`) into Antigravity & VS Code user configs via `scripts/sync_mcp_configs.py` using `WOLF_MCP_BEARER_TOKEN` and `CODACY_ACCOUNT_TOKEN` from `.env` (zero secrets in git).
6. Starts the **Docker Compose** backend (`pg` on `:5199` + `ollama` on `:11434`; pass `--full-compose` to run `app` in Docker too — default keeps the bench UI native on `:9110` for zero-friction hot-plug USB/iOS/UART).
7. Installs the **LA Tech Bench Diagnosis** launcher on your Cinnamon Desktop (`~/Desktop`) and application menu.

Useful flags: `./install.sh --yes-sudo`, `--skip-docker`, `--skip-desktop`, `--skip-drivers`, `--skip-tailscale`, `--full-compose`, `--lan`, `--render-systemd`.

Then edit `.env` (gitignored) to add your AI keys (`OLLAMA_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `OPENAI_API_KEY` — or point `OLLAMA_BASE_URL` to a local Ollama instance), and **double-click `LA Tech Bench Diagnosis`** on your desktop — or launch from terminal:

```bash
./diagnosis/la-diag serve --host 127.0.0.1 --port 9110
# Or expose on shop LAN:
./diagnosis/la-diag serve --host 0.0.0.0 --port 9110
```

Open `http://127.0.0.1:9110` in any browser on the bench. The default port is `9110` (change via `LA_TECH_PORT` in `.env`).

### LAN Security (required for `--host 0.0.0.0`)
When the bench console is bound to the shop LAN, set a bearer token in `.env` so only your bench tablets/workstations can reach the API (and the customer data in it):

```bash
# .env
LA_TECH_AUTH_TOKEN=<long-random-string>
```

Clients authenticate with `Authorization: Bearer <token>` (curl/API callers) or once via `http://<bench-ip>:9110/?token=<token>` (browser pins it in `localStorage`). Without a token set, localhost-only deployments run open as before. `/api/health` always stays open for liveness probes.

### Optional `systemd` Boot Service (HITL)
```bash
./scripts/setup_shop_node.sh --render-systemd --lan
```
This writes `scripts/la-tech-diagnosis.service` locally and prints the exact `sudo cp` / `systemctl` commands for manual installation.

## Bench Workflow
1. **Lock Work Order #:** Type a Work Order # or scan a QR/barcode (plain `1042`, `WO-1042`, JSON QR, URL QR, or `WO:1042`), add the **Reported Issue**, pick **Hardware/Software focus**, **connection type**, and **AI engine**, then press `Enter`.
2. **Select the Exact Device Platform:** Click the exact platform on the bench (**iOS**, **macOS**, **Android**, **Samsung**, **PC**, **PS5**, **PS4**, **Xbox**, **Switch**, **Steam Deck**, **Quest VR**, or **Data Recovery**) — one focused session per device, no shotgun "scan all" noise, and the AI automatically loads that platform's scoped `AGENT.md` playbook.
3. **Review, Copy & Repair:**
   - Filter by **Hardware / Software / Safety** checks and view wall-clock speed (`ms`).
   - Click **AI Summary** for the ensemble technician brief (Ollama + Claude + Gemini; engine failures are isolated, never blocking).
   - Click **Copy Tech Notes** to paste straight into the company pipeline (or preview **Pipeline Sync**).
   - Click **Pull Manuals** (or auto-suggested part chips) for step-by-step iFixit replacement guides, OEM manuals, and local PDFs in `diagnosis/manuals/`.
   - Inspect the immutable JSONL trail via **View Audit Log** or print via **Print Intake Sheet**. Every run is also stored in the work-order database — **PostgreSQL on port 5199** when `LA_TECH_PG_DSN` is set in `.env` (the store — unreachable pg fails loudly, no fallback), or local SQLite (`diagnosis/logs/la_tech.db`, perms `0600`) when the DSN is unset — searchable via **Search Work Orders**.

## CLI Quick Reference
```bash
./diagnosis/la-diag serve --host 0.0.0.0 --port 9110    # Web UI
./diagnosis/la-diag tools                               # tool/endpoint readiness
./diagnosis/la-diag triage --target pc,macos --work-order WO-1042
./diagnosis/la-diag manuals "iPhone 15 Pro battery"
./diagnosis/la-diag ai WO-1042                          # AI ensemble technician brief
./diagnosis/la-diag ai-status                           # engine auth readiness (no tokens spent)
./diagnosis/la-diag logs --ticket WO-1042               # immutable audit trail
./diagnosis/la-diag verify-hash /path/to/clone.img --expected <sha256>
```

`triage --target` requires an explicit platform: `ios/apple`, `macos`, `android`, `samsung`, `pc`, `ps5`, `ps4`, `switch`, `quest`, `steam`, `xbox`, `data_recovery` (comma-separated allowed, aliases like `steamdeck`, `oculus`, `ps4pro` supported; wildcard `all` is disabled).

## Safety Protocol
All operations enforce [AGENT.md](AGENT.md): read-only default, zero destructive commands (`FORBIDDEN_BINARIES` + enforced `FORBIDDEN_TOKENS` — including `fastboot oem unlock` / `flashing unlock` patterns), 1.5x destination space HALT rule for data recovery, I/O error HALT triggers, per-platform crash isolation, and fsynced JSONL audit logs in `diagnosis/logs/`.

## Central RX 7900 XTX Node + Parallel MacBook Apple Node
- **Central Shop Node (AMD Ryzen + RX 7900 XTX 24 GB + 64 GB RAM + NVMe/SSD):**
  - Copy `scripts/ollama-7900xtx-override.conf.template` to `/etc/systemd/system/ollama.service.d/override.conf` (HITL), reload `ollama`, and run `ollama pull deepseek-r1:14b` (daily) / `ollama pull deepseek-r1:32b` (deep RCA).
  - Keep the NVMe/SSD Data Recovery staging vault quarantined off SMB/NFS shares and desktop indexers (`>= 1.5x` source volume free space).
  - Serves the bench UI on `:9110` — set `LA_TECH_AUTH_TOKEN` in `.env` (see LAN Security above).
- **Parallel MacBook Apple Node (macOS) & Satellite Benches:**
  - Run `./scripts/setup_shop_node.sh` (plus `brew install libimobiledevice` on macOS) and set `OLLAMA_BASE_URL=http://<CENTRAL_7900XTX_IP>:11434` and `OLLAMA_MODEL=deepseek-r1:14b` in `.env` so every bench shares the 7900 XTX GPU over LAN.

## Containerized Deployment (Docker Compose)
```bash
# .env needs: LA_TECH_PG_PASSWORD (strong!), optional OLLAMA_* and LA_TECH_AUTH_TOKEN
docker compose up -d          # app (:9110) + postgres (:5199) + ollama (:11434 internal)
docker compose ps             # all services healthy
```
- **app** — bench console (python 3.13-slim + apt diagnostic tools, USB passthrough commented in)
- **pg** — PostgreSQL 17 work-order store on port 5199, data in the `pg_data` volume
- **ollama** — Ollama server (GPU passthrough blocks commented for NVIDIA/AMD), models in the `ollama_models` volume; `ollama-init` seeds the model from `OLLAMA_MODEL` (skipped gracefully if using ollama.com cloud)

Audit logs/reports live in the `app_logs` volume; all data survives `docker compose down`. The app talks to pg via `LA_TECH_PG_DSN` wired in compose (port 5199) — when the DSN is set, PostgreSQL is the only store (no fallback).

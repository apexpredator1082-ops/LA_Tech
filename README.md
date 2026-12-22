# LA Tech // PS5Guys — Rapid Hardware & Software Diagnosis Console

Standalone, strictly **read-only** bench intake & diagnostic console for **iOS, macOS, Android, PC, PS5, and Data Recovery** — governed by [AGENT.md](AGENT.md) and scoped `AGENT.md` playbooks in every subdirectory.

## Shop Node Quickstart (Debian Trixie / Cinnamon)

```bash
git clone https://github.com/complexsimplcitymedia/LA_TECH.git
cd LA_TECH
./install.sh
```

`./install.sh` creates/updates the `la-tech` conda env (or `.venv` fallback), installs Python dependencies, runs `pytest`, and installs the **LA Tech Bench Diagnosis** launcher on your Cinnamon Desktop (`~/Desktop`) and application menu.

Then edit `.env` (gitignored) to add your `OLLAMA_API_KEY` (or point `OLLAMA_BASE_URL` to a local Ollama instance), and **double-click `LA Tech Bench Diagnosis`** on your desktop — or launch from terminal:

```bash
./diagnosis/la-diag serve --host 127.0.0.1 --port 8765
# Or expose on shop LAN:
./diagnosis/la-diag serve --host 0.0.0.0 --port 8765
```

Open `http://127.0.0.1:8765` in any browser on the bench.

### Optional `systemd` Boot Service (HITL)
```bash
./scripts/setup_shop_node.sh --render-systemd --lan
```
This writes `scripts/la-tech-diagnosis.service` locally and prints the exact `sudo cp` / `systemctl` commands for manual installation.

## Bench Workflow
1. **Lock Work Order #:** Type a Work Order # or scan a QR/barcode (plain `1042`, `WO-1042`, JSON QR, URL QR, or `WO:1042`) and press `Enter`.
2. **Run Parallel Hardware & Software Scan:** Click **Full Bench Scan** or a specific platform (**iOS**, **macOS**, **Android**, **PC**, **PS5**, **Data Recovery**).
3. **Review, Copy & Repair:**
   - Filter by **Hardware / Software / Safety** checks and view wall-clock speed (`ms`).
   - Click **AI Summary (Ollama)** for a fast root-cause brief.
   - Click **Copy Tech Notes** to paste straight into the company pipeline (or preview **Pipeline Sync**).
   - Click **Pull Manuals** (or auto-suggested part chips) for step-by-step iFixit replacement guides, OEM manuals, and local PDFs in `diagnosis/manuals/`.
   - Inspect the immutable JSONL trail via **View Audit Log** or print via **Print Intake Sheet**.

## CLI Quick Reference
```bash
./diagnosis/la-diag tools
./diagnosis/la-diag triage --target pc,macos --work-order WO-1042
./diagnosis/la-diag manuals "iPhone 15 Pro battery"
./diagnosis/la-diag logs --ticket WO-1042
./diagnosis/la-diag verify-hash /path/to/clone.img --expected <sha256>
```

## Safety Protocol
All operations enforce [AGENT.md](AGENT.md): read-only default, zero destructive commands, 1.5x destination space HALT rule for data recovery, I/O error HALT triggers, and fsynced JSONL audit logs in `diagnosis/logs/`.

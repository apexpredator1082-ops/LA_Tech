# LA Tech Bench Runbook & Phase-2 Roadmap

Operational guide for bringing up the read-only LA Tech bench console on shop
hardware, plus architectural notes for Phase 2.

---

## 1. Day-1 Shop Bench Setup

1. Clone the repo and place the master `latech.env` from Google Drive at the
   repo root as `.env` (gitignored, never commit).
2. Run the one-command installer for your bench OS (both enforce a **single
   unified Docker Desktop instance** with zero duplicate-daemon conflicts):
   - **Linux bench (`100.110.82.91`):**
     ```bash
     ./install.sh
     ```
   - **Apple / MacBook bench (Xcode + Apple Configurator + Homebrew + Docker Desktop):**
     ```bash
     ./install.apple.sh
     ```
3. On Linux, confirm host `usbmuxd` is active for iOS USB sessions:
   ```bash
   sudo systemctl enable --now usbmuxd
   ```

### Mode A — Hybrid Bench (Recommended for Physical Hardware)
Run PostgreSQL (`:5199`) and Ollama (`:11434`) in Docker, and run the FastAPI
bench console **natively on the Linux host** so udev hot-plug, `usbmuxd`, `adb`,
`fastboot`, `smartctl`, `nvme-cli`, and `/dev/ttyUSB*` UART work natively with
zero container cgroup/GID friction:

```bash
docker compose up -d pg ollama
# Activate the uv or conda-forge env created by install.sh, then:
python -m diagnosis.cli serve --host 100.110.82.91 --port 9110
```

### Mode B — All-Docker Bench (Hot-Plug USB + UART Overlay)
If you want the entire stack containerized on the bench, layer
`docker-compose.bench.yml` so hot-plugged USB devices (DFU, Recovery, Odin, RCM,
ADB), host `usbmuxd` (`/var/run/usbmuxd`), and passive RX UART adapters stay
visible inside `la_tech_app`:

```bash
docker compose -f docker-compose.yml -f docker-compose.bench.yml up -d --build
```

Verify your host `dialout` and `plugdev` GIDs if USB/UART reports permission
denied (`getent group dialout plugdev`) and set `LA_TECH_DIALOUT_GID` /
`LA_TECH_PLUGDEV_GID` in `.env` if they differ from `20` / `46`.

### Binding the Host Terminal CLI to the Running Container
Use `./scripts/latech-cli` to drive the containerized bench CLI straight from
your host terminal (or drop into a live shell inside `la_tech_app`):

```bash
./scripts/latech-cli shell                                          # interactive bash inside la_tech_app
./scripts/latech-cli --help                                         # list bench CLI subcommands
./scripts/latech-cli triage --ticket WO-1042 --target apple         # run read-only triage from host CLI
```

---

## 2. Sign-In & First-Device Bench Workflow

1. Open `http://100.110.82.91:9110` (redirects to `/login`; fail-closed by default).
2. Sign in with `LA_TECH_UI_USER` / `LA_TECH_UI_PASSWORD` from `.env`.
3. Lock the work order ID (`WO-...`), enter the customer's reported symptom, and
   explicitly click the **single** matching device lane (no shotgun `"all"` scans).
4. Review the read-only telemetry + specialist brief (90%–100% confidence gate,
   live PII-scrubbed web research anchored on detected OS/firmware version, and
   `AI-AUTOMATABLE (post-approval)` vs `HUMAN-IN-THE-LOOP (HITL)` owner).
5. Present the diagnosis and ETA to the customer **before** any repair or write
   operation is performed.

### Hardware Quick Checks
- **iOS (`apple`):** Unlock & tap *Trust This Computer* on the phone so host
  `usbmuxd` exposes `ideviceinfo` + `idevicecrashreport -k`.
- **Android / Samsung / Quest (`android`, `samsung`, `quest`):** Enable USB
  Debugging for `adb`, or connect in Download/Odin mode (`04e8` sysfs probe).
- **PS5 / PS4 (`ps5`, `ps4`):** Connect USB-UART adapter **RX + GND only**
  (never connect TX or 5V/3.3V power pin) for passive boot/error-code capture.
- **Switch / Xbox (`switch`, `xbox`):** USB sysfs detection (normal + Switch RCM
  `0955:7321`).
- **PC / Data Recovery (`pc`, `data_recovery`):** Strictly read-only `lsblk`,
  `smartctl -H`, `nvme smart-log`, and `dmesg` pre-flight. Never run repairs on
  original customer media; image to a verified clone first.

---

## 3. Phase-2 Architecture Notes (Deferred Until Bench PoC Validates)

- **Frontend / Backend Split (IONOS Deploy Now + Local Shop AI Server):**
  - Keep the Python FastAPI triage engine, USB/UART drivers, PostgreSQL (`:5199`),
    and Ollama GPU inference **strictly on the local shop AI server** (backend
    needs direct hardware bus + local LAN speed).
  - Wrap the bench UI in a lightweight **Vite / React (or Angular) static JS
    frontend** so it can deploy directly via IONOS GitHub web hosting if needed,
    talking to the shop API over Tailscale/HTTPS with explicit CORS allowlist.
- **Dedicated Shop AI Server & Parallel Multi-USB Bench Hub:**
  - Dedicated tower with a multi-port powered USB hub: **CPU handles parallel
    per-port USB/UART read-only triage sessions** while the **GPU runs local
    Ollama inference** concurrently.
  - Optional 2–3 node **Docker Swarm** (`docker-stack.yml`) if adding a MacBook
    node for Xcode/iOS triage (`./install.sh` includes the macOS Xcode path) —
    no Kubernetes overhead. Linux DFU (`irecovery`) also remains available on the
    primary Linux AI node.
- **Shop Domain & Strict Separation (`latech-repairs.com`):**
  - Keep all shop infrastructure, GitHub account, and IONOS domain completely
    separate from personal VPS / Caddy servers.
  - Configure `latech-repairs.com` forwarding to `https://ps5guys.com` directly
    in the IONOS domain dashboard (IONOS REST API does not expose forwarding).
  - Never route shop customer diagnostic logs or work orders into personal
    memory/MCP systems; all shop data stays in shop PostgreSQL (`:5199`) and
    local `audit.jsonl`.

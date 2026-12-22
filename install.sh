#!/usr/bin/env bash
set -euo pipefail

# LA Tech Standalone Shop Node One-Command Installer (Debian/Ubuntu / Cinnamon)
# Installs (with explicit HITL approval before any sudo step):
#   1. Read-only bench hardware/USB drivers & diagnostic tools (iOS, Android, USB, SMART, UART, Recovery)
#   2. Docker Engine + Docker Compose plugin (official Docker APT repo)
#   3. Docker Desktop for Linux (.deb — includes Docker MCP Toolkit / MCP services)
#   4. Tailscale client + optional tailnet join (reads TAILSCALE_AUTH_KEY from .env)
#   5. Repo Python environment (la-tech conda env or .venv), .env scaffold, and offline pytest
#   6. Wolf Logic + Codacy MCP server configs (Antigravity & VS Code, tokens from .env)
#   7. Docker Compose stack (PostgreSQL :5199 + Ollama :11434; or --full-compose for containerized UI too)
#   8. Cinnamon / FreeDesktop launcher
#
# Usage:
#   ./install.sh                   # Full interactive HITL install (recommended on new shop node)
#   ./install.sh --yes-sudo        # Explicitly authorize sudo steps without interactive prompt
#   ./install.sh --skip-docker     # Skip Docker Engine / Desktop / Compose setup
#   ./install.sh --skip-desktop    # Install Docker Engine + Compose only (skip Docker Desktop)
#   ./install.sh --skip-tailscale  # Skip Tailscale install / tailnet join
#   ./install.sh --full-compose    # Bring up pg + ollama + app in Docker Compose
#   ./install.sh --lan             # Bind bench UI to 0.0.0.0 (pass-through to setup_shop_node.sh)
#   ./install.sh --render-systemd  # Render systemd unit template (pass-through)

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

SKIP_DOCKER=false
SKIP_DESKTOP=false
SKIP_DRIVERS=false
SKIP_TAILSCALE=false
FULL_COMPOSE=false
YES_SUDO=false
PASS_ARGS=()

for arg in "$@"; do
  case "$arg" in
    --skip-docker)    SKIP_DOCKER=true ;;
    --skip-desktop)   SKIP_DESKTOP=true ;;
    --skip-drivers)   SKIP_DRIVERS=true ;;
    --skip-tailscale) SKIP_TAILSCALE=true ;;
    --full-compose)   FULL_COMPOSE=true ;;
    --yes-sudo)       YES_SUDO=true ;;
    --help|-h)
      sed -n '4,23p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *)                PASS_ARGS+=("$arg") ;;
  esac
done

echo "=== LA Tech // PS5Guys Shop Node Installer ==="
echo "Repo root: ${REPO_ROOT}"

confirm_sudo() {
  local reason="$1"
  if [[ "${YES_SUDO}" == "true" ]]; then
    return 0
  fi
  if [[ ! -t 0 ]]; then
    echo "  [HITL] Non-interactive shell: skipping sudo step (${reason}). Re-run with --yes-sudo to authorize."
    return 1
  fi
  echo ""
  read -r -p "[HITL] Authorize sudo to ${reason}? [y/N] " reply
  [[ "${reply}" =~ ^[Yy]$ ]]
}

# ---------------------------------------------------------------------------
# 1. Read-only bench hardware/USB drivers & diagnostic tools
# ---------------------------------------------------------------------------
BENCH_APT_PKGS=(
  usbutils
  libimobiledevice-utils
  usbmuxd
  android-tools-adb
  android-tools-fastboot
  smartmontools
  gddrescue
  dmidecode
  screen
  curl
  ca-certificates
  gnupg
)

if [[ "${SKIP_DRIVERS}" == "false" ]] && command -v apt-get >/dev/null 2>&1; then
  NEED_DRIVERS=false
  for bin_name in idevice_id adb fastboot lsusb smartctl ddrescue dmidecode screen curl; do
    if ! command -v "${bin_name}" >/dev/null 2>&1; then
      NEED_DRIVERS=true
      break
    fi
  done

  if [[ "${NEED_DRIVERS}" == "true" ]]; then
    echo ""
    echo "[Step 1/8] Missing shop-bench hardware/USB diagnostic tools detected."
    if confirm_sudo "install read-only bench tools (${BENCH_APT_PKGS[*]}) and enable usbmuxd"; then
      sudo apt-get update
      sudo apt-get install -y "${BENCH_APT_PKGS[@]}"
      sudo systemctl enable --now usbmuxd || true
      for grp in dialout plugdev; do
        if getent group "${grp}" >/dev/null 2>&1 && ! id -nG "${USER}" | grep -qw "${grp}"; then
          sudo usermod -aG "${grp}" "${USER}" || true
        fi
      done
    fi
  else
    echo "[Step 1/8] Shop-bench hardware/USB diagnostic tools already installed."
  fi
elif [[ "${SKIP_DRIVERS}" == "false" && "$(uname -s)" == "Darwin" ]]; then
  echo ""
  echo "[Step 1/8] macOS Apple Bench detected — checking Xcode, Apple Configurator, and Homebrew tools..."
  if ! xcode-select -p >/dev/null 2>&1; then
    echo "  Triggering Xcode Command Line Tools installer..."
    xcode-select --install || true
  else
    echo "  [OK] Xcode CLI tools: $(xcode-select -p)"
  fi
  if command -v brew >/dev/null 2>&1; then
    for pkg in libimobiledevice smartmontools mas; do
      if ! brew list "${pkg}" >/dev/null 2>&1; then
        echo "  Installing Homebrew package: ${pkg}..."
        brew install "${pkg}" || true
      fi
    done
    if [[ ! -d "/Applications/Xcode.app" ]]; then
      echo "  [MacBook] Full Xcode not found in /Applications/Xcode.app."
      echo "            Install via App Store or CLI (requires Apple ID sign-in in App Store):"
      echo "              mas install 497799835   # Xcode"
      echo "              mas install 1037126344  # Apple Configurator 2 (DFU Revive)"
      echo "            Then run: sudo xcode-select -s /Applications/Xcode.app/Contents/Developer && sudo xcodebuild -license accept"
    else
      echo "  [OK] Full Xcode installed at /Applications/Xcode.app"
    fi
  else
    echo "  [WARN] Homebrew not found — install from https://brew.sh then run: brew install libimobiledevice smartmontools mas"
  fi
fi

# ---------------------------------------------------------------------------
# 2. Docker Engine + Docker Compose plugin
# ---------------------------------------------------------------------------
install_docker_engine() {
  local os_id codename
  # shellcheck disable=SC1091
  source /etc/os-release
  os_id="${ID:-debian}"
  codename="${VERSION_CODENAME:-trixie}"
  # Docker publishes Debian repos under 'debian' and Ubuntu repos under 'ubuntu'
  if [[ "${os_id}" != "ubuntu" && "${os_id}" != "debian" ]]; then
    if [[ "${ID_LIKE:-}" == *ubuntu* ]]; then
      os_id="ubuntu"
    else
      os_id="debian"
    fi
  fi

  sudo install -m 0755 -d /etc/apt/keyrings
  if [[ ! -f /etc/apt/keyrings/docker.asc ]]; then
    sudo curl -fsSL "https://download.docker.com/linux/${os_id}/gpg" -o /etc/apt/keyrings/docker.asc
    sudo chmod a+r /etc/apt/keyrings/docker.asc
  fi

  echo \
    "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/${os_id} ${codename} stable" \
    | sudo tee /etc/apt/sources.list.d/docker.list >/dev/null

  sudo apt-get update
  sudo apt-get install -y \
    docker-ce \
    docker-ce-cli \
    containerd.io \
    docker-buildx-plugin \
    docker-compose-plugin
  sudo systemctl enable --now docker || true
  if getent group docker >/dev/null 2>&1 && ! id -nG "${USER}" | grep -qw docker; then
    sudo usermod -aG docker "${USER}" || true
    echo "  Added ${USER} to 'docker' group (log out/in or run 'newgrp docker' if docker requires sudo)."
  fi
}

if [[ "${SKIP_DOCKER}" == "false" ]] && command -v apt-get >/dev/null 2>&1; then
  if command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then
    echo "[Step 2/8] Docker Engine & Docker Compose plugin already installed."
  else
    echo ""
    echo "[Step 2/8] Docker Engine / Docker Compose plugin not found."
    if confirm_sudo "install Docker Engine + Docker Compose plugin from Docker's official APT repo"; then
      install_docker_engine
    fi
  fi
fi

# ---------------------------------------------------------------------------
# 3. Docker Desktop for Linux (includes MCP Toolkit / MCP services)
# ---------------------------------------------------------------------------
if [[ "${SKIP_DOCKER}" == "false" && "${SKIP_DESKTOP}" == "false" ]] && command -v apt-get >/dev/null 2>&1; then
  if dpkg -s docker-desktop >/dev/null 2>&1; then
    echo "[Step 3/8] Docker Desktop already installed."
  else
    echo ""
    echo "[Step 3/8] Docker Desktop (for MCP Toolkit / MCP services) not installed."
    if confirm_sudo "download and install Docker Desktop for Linux (.deb)"; then
      ARCH="$(dpkg --print-architecture)"
      if [[ "${ARCH}" != "amd64" ]]; then
        echo "  [WARN] Docker Desktop .deb is only published for amd64 (host is ${ARCH}); skipping Desktop."
      else
        TMP_DEB="$(mktemp --suffix=.deb)"
        trap 'rm -f "${TMP_DEB}"' EXIT
        echo "  Downloading Docker Desktop for Linux (amd64)..."
        curl -fL "https://desktop.docker.com/linux/main/amd64/docker-desktop-amd64.deb" -o "${TMP_DEB}"
        sudo apt-get update
        sudo apt-get install -y "${TMP_DEB}"
        rm -f "${TMP_DEB}"
        trap - EXIT
        echo "  Docker Desktop installed — launch 'Docker Desktop' from your app menu to enable MCP Toolkit."
      fi
    fi
  fi
fi

# ---------------------------------------------------------------------------
# 4. Tailscale client & tailnet join (HITL)
# ---------------------------------------------------------------------------
if [[ "${SKIP_TAILSCALE}" == "false" ]]; then
  if ! command -v tailscale >/dev/null 2>&1; then
    echo ""
    echo "[Step 4/8] Tailscale not installed."
    if confirm_sudo "install Tailscale client (official tailscale.com installer)"; then
      curl -fsSL https://tailscale.com/install.sh | sudo sh
    fi
  else
    echo "[Step 4/8] Tailscale already installed."
  fi

  if command -v tailscale >/dev/null 2>&1 && [[ -f "${REPO_ROOT}/.env" ]]; then
    if grep -qE '^TAILSCALE_AUTH_KEY=.+' "${REPO_ROOT}/.env"; then
      TS_STATE="$(tailscale status --json 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin).get("BackendState","Unknown"))' 2>/dev/null || echo "Unknown")"
      if [[ "${TS_STATE}" != "Running" ]]; then
        if confirm_sudo "join this work node to your Tailscale tailnet via scripts/tsnet_connect.sh --join"; then
          bash "${REPO_ROOT}/scripts/tsnet_connect.sh" --join || true
        fi
      else
        bash "${REPO_ROOT}/scripts/tsnet_connect.sh" || true
      fi
    fi
  fi
fi

# ---------------------------------------------------------------------------
# 5. Core shop-node Python environment, .env, and offline pytest
# ---------------------------------------------------------------------------
echo ""
echo "[Step 5/8] Setting up Python environment, .env, and running offline tests..."
bash "${REPO_ROOT}/scripts/setup_shop_node.sh" "${PASS_ARGS[@]}"

# Auto-generate a strong LA_TECH_PG_PASSWORD + wire LA_TECH_PG_DSN if still placeholder
if [[ -f "${REPO_ROOT}/.env" ]]; then
  if grep -qE '^LA_TECH_PG_PASSWORD=(change-me-strong|)$' "${REPO_ROOT}/.env"; then
    GEN_PW="$(python3 -c 'import secrets; print(secrets.token_hex(24))')"
    sed -i "s|^LA_TECH_PG_PASSWORD=.*|LA_TECH_PG_PASSWORD=${GEN_PW}|" "${REPO_ROOT}/.env"
    if grep -qE '^LA_TECH_PG_DSN=$' "${REPO_ROOT}/.env"; then
      sed -i "s|^LA_TECH_PG_DSN=$|LA_TECH_PG_DSN=postgresql://latech:${GEN_PW}@127.0.0.1:5199/la_tech|" "${REPO_ROOT}/.env"
    fi
    chmod 600 "${REPO_ROOT}/.env"
    echo "  Generated strong LA_TECH_PG_PASSWORD and wired LA_TECH_PG_DSN in .env (chmod 600)."
  fi
fi

# ---------------------------------------------------------------------------
# 6. Sync Wolf Logic + Codacy MCP server configs (Antigravity & VS Code)
# ---------------------------------------------------------------------------
echo ""
echo "[Step 6/8] Syncing MCP server configs from .env..."
python3 "${REPO_ROOT}/scripts/sync_mcp_configs.py"

# ---------------------------------------------------------------------------
# 7. Start Docker Compose services (pg :5199 + ollama :11434; or full stack)
# ---------------------------------------------------------------------------
if [[ "${SKIP_DOCKER}" == "false" ]] && command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then
  echo ""
  echo "[Step 7/8] Bringing up Docker Compose services..."
  COMPOSE_CMD=(docker compose -f "${REPO_ROOT}/docker-compose.yml")
  if ! docker info >/dev/null 2>&1; then
    echo "  [NOTE] Docker daemon not reachable as ${USER} yet (you may need to log out/in for 'docker' group or start Docker Desktop)."
    echo "  Once Docker is running, start the stack with:"
    if [[ "${FULL_COMPOSE}" == "true" ]]; then
      echo "    docker compose up -d"
    else
      echo "    docker compose up -d pg ollama"
    fi
  else
    if [[ "${FULL_COMPOSE}" == "true" ]]; then
      "${COMPOSE_CMD[@]}" up -d
    else
      # Recommended bench mode: containerized Postgres (:5199) + Ollama (:11434),
      # native bench UI (:9110) for zero-friction hot-plug USB/iOS/UART access.
      "${COMPOSE_CMD[@]}" up -d pg ollama
    fi
    "${COMPOSE_CMD[@]}" ps
  fi
fi

# ---------------------------------------------------------------------------
# 8. Install Cinnamon / FreeDesktop launcher
# ---------------------------------------------------------------------------
echo ""
echo "[Step 8/8] Installing LA Tech Bench Diagnosis desktop launcher..."
ICON_DIR="${HOME}/.local/share/icons"
APP_DIR="${HOME}/.local/share/applications"
ICON_TARGET="${ICON_DIR}/la-tech-diagnosis.svg"
DESKTOP_NAME="la-tech-diagnosis.desktop"

mkdir -p "${ICON_DIR}" "${APP_DIR}"
cp "${REPO_ROOT}/scripts/la-tech-icon.svg" "${ICON_TARGET}"
chmod +x "${REPO_ROOT}/scripts/launch_bench_ui.sh" "${REPO_ROOT}/install.sh"

render_desktop() {
  local dest="$1"
  sed \
    -e "s|__REPO_DIR__|${REPO_ROOT}|g" \
    -e "s|__ICON_PATH__|${ICON_TARGET}|g" \
    "${REPO_ROOT}/scripts/la-tech-diagnosis.desktop.template" > "${dest}"
  chmod +x "${dest}"
}

APP_DESKTOP="${APP_DIR}/${DESKTOP_NAME}"
render_desktop "${APP_DESKTOP}"
echo "  Installed app menu entry: ${APP_DESKTOP}"

if [[ -d "${HOME}/Desktop" ]]; then
  USER_DESKTOP="${HOME}/Desktop/${DESKTOP_NAME}"
  render_desktop "${USER_DESKTOP}"
  if command -v gio >/dev/null 2>&1; then
    gio set "${USER_DESKTOP}" metadata::trusted true 2>/dev/null || true
  fi
  echo "  Installed Cinnamon desktop icon: ${USER_DESKTOP}"
else
  echo "  ~/Desktop not found — available in Cinnamon application menu."
fi

if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "${APP_DIR}" 2>/dev/null || true
fi

echo ""
echo "=== Install Complete ==="
echo "Verify bench tools: ${REPO_ROOT}/diagnosis/la-diag tools"
echo "Double-click 'LA Tech Bench Diagnosis' on your Cinnamon Desktop, or run:"
echo "  ${REPO_ROOT}/scripts/launch_bench_ui.sh"

#!/usr/bin/env bash
set -euo pipefail

# LA Tech Standalone Linux Bench One-Command Installer (Debian/Ubuntu/Cinnamon)
# For macOS / MacBook bench nodes, run: ./install.apple.sh
#
# Installs (with explicit HITL approval before any sudo step):
#   1. Read-only bench hardware/USB/UART/SMART drivers & diagnostic CLIs
#   2. Single unified Docker Desktop for Linux (CLI + Compose + Desktop; stops any
#      duplicate native docker.service daemon so there is NEVER a second Docker instance)
#   3. Tailscale client + optional tailnet join (reads TAILSCALE_AUTH_KEY from .env)
#   4. Repo Python environment (uv or conda-forge), .env check, and offline pytest
#   5. Wolf Logic + Codacy MCP server configs (Antigravity & VS Code, tokens from .env)
#   6. Docker Compose stack (pg :5199 + ollama :11434; or --full-compose with bench USB overlay)
#   7. Cinnamon / FreeDesktop launcher
#
# Usage:
#   ./install.sh                   # Full interactive HITL install (recommended on new shop node)
#   ./install.sh --yes-sudo        # Explicitly authorize sudo steps without interactive prompt
#   ./install.sh --full-compose    # Run pg + ollama + containerized app with USB/UART bench overlay
#   ./install.sh --engine-only     # Headless server fallback: Docker Engine only (no Docker Desktop)
#   ./install.sh --skip-docker     # Skip Docker installation and Compose startup
#   ./install.sh --skip-tailscale  # Skip Tailscale install / tailnet join
#   ./install.sh --skip-drivers    # Skip apt bench hardware tool installs

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [[ "$(uname -s)" == "Darwin" ]]; then
  echo "macOS detected — delegating to ./install.apple.sh..."
  exec bash "${REPO_ROOT}/install.apple.sh" "$@"
fi

SKIP_DOCKER=false
ENGINE_ONLY=false
SKIP_DRIVERS=false
SKIP_TAILSCALE=false
FULL_COMPOSE=false
YES_SUDO=false
PASS_ARGS=()

for arg in "$@"; do
  case "$arg" in
    --skip-docker)    SKIP_DOCKER=true ;;
    --engine-only|--skip-desktop) ENGINE_ONLY=true ;;
    --skip-drivers)   SKIP_DRIVERS=true ;;
    --skip-tailscale) SKIP_TAILSCALE=true ;;
    --full-compose)   FULL_COMPOSE=true ;;
    --yes-sudo)       YES_SUDO=true ;;
    --help|-h)
      sed -n '4,24p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *)                PASS_ARGS+=("$arg") ;;
  esac
done

echo "=== LA Tech // PS5Guys Linux Bench Installer ==="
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
# 1. Read-only bench hardware/USB/UART/SMART drivers & diagnostic tools
# ---------------------------------------------------------------------------
BENCH_APT_PKGS=(
  usbutils
  pciutils
  libimobiledevice-utils
  usbmuxd
  android-tools-adb
  android-tools-fastboot
  smartmontools
  nvme-cli
  ethtool
  lm-sensors
  gddrescue
  dmidecode
  screen
  curl
  ca-certificates
  gnupg
)

if [[ "${SKIP_DRIVERS}" == "false" ]] && command -v apt-get >/dev/null 2>&1; then
  NEED_DRIVERS=false
  for bin_name in idevice_id adb fastboot lsusb smartctl nvme ddrescue dmidecode screen curl; do
    if ! command -v "${bin_name}" >/dev/null 2>&1; then
      NEED_DRIVERS=true
      break
    fi
  done

  if [[ "${NEED_DRIVERS}" == "true" ]]; then
    echo ""
    echo "[Step 1/7] Installing missing Linux shop-bench hardware/USB diagnostic tools..."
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
    echo "[Step 1/7] Linux shop-bench hardware/USB diagnostic tools already installed."
  fi
fi

# ---------------------------------------------------------------------------
# 2. Single Unified Docker (Docker Desktop for Linux; eliminates dual-daemon split)
# ---------------------------------------------------------------------------
configure_docker_apt_repo() {
  local os_id codename
  # shellcheck disable=SC1091
  source /etc/os-release
  os_id="${ID:-debian}"
  codename="${VERSION_CODENAME:-trixie}"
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
}

wait_for_docker_daemon() {
  local tries=0
  while (( tries < 30 )); do
    if docker info >/dev/null 2>&1; then
      return 0
    fi
    sleep 2
    tries=$((tries + 1))
  done
  return 1
}

install_unified_docker() {
  local arch
  arch="$(dpkg --print-architecture)"

  # Always configure official Docker APT repo so CLI + Compose plugin are current
  configure_docker_apt_repo

  if [[ "${ENGINE_ONLY}" == "true" || "${arch}" != "amd64" ]]; then
    if [[ "${arch}" != "amd64" && "${ENGINE_ONLY}" == "false" ]]; then
      echo "  [INFO] Host architecture is ${arch} (Docker Desktop is amd64-only); installing single Docker Engine."
    fi
    sudo apt-get install -y \
      docker-ce \
      docker-ce-cli \
      containerd.io \
      docker-buildx-plugin \
      docker-compose-plugin
    sudo systemctl enable --now docker || true
    if getent group docker >/dev/null 2>&1 && ! id -nG "${USER}" | grep -qw docker; then
      sudo usermod -aG docker "${USER}" || true
    fi
    return 0
  fi

  # Single-daemon Docker Desktop setup:
  # Install ONLY CLI/Compose plugins (never a competing docker-ce daemon) + Docker Desktop .deb.
  sudo apt-get install -y docker-ce-cli docker-buildx-plugin docker-compose-plugin

  if ! dpkg -s docker-desktop >/dev/null 2>&1; then
    local tmp_deb
    tmp_deb="$(mktemp --suffix=.deb)"
    echo "  Downloading Docker Desktop for Linux (amd64)..."
    curl -fL "https://desktop.docker.com/linux/main/amd64/docker-desktop-amd64.deb" -o "${tmp_deb}"
    sudo apt-get install -y "${tmp_deb}"
    rm -f "${tmp_deb}"
  fi

  # Eliminate dual-Docker confusion: stop & disable any native system docker.service
  # so Docker Desktop ('desktop-linux') is the ONLY active Docker daemon on this bench.
  if systemctl list-unit-files docker.service >/dev/null 2>&1; then
    echo "  Disabling duplicate native docker.service/docker.socket so Docker Desktop is the single daemon..."
    sudo systemctl disable --now docker.service docker.socket 2>/dev/null || true
  fi

  # Start Docker Desktop user service and lock the CLI context to desktop-linux
  systemctl --user enable --now docker-desktop 2>/dev/null || true
  if docker context ls --format '{{.Name}}' 2>/dev/null | grep -qx 'desktop-linux'; then
    docker context use desktop-linux >/dev/null 2>&1 || true
  fi
  echo "  Waiting for unified Docker Desktop daemon..."
  wait_for_docker_daemon || echo "  [NOTE] Launch Docker Desktop once from your desktop session to finish first-time startup."
}

if [[ "${SKIP_DOCKER}" == "false" ]] && command -v apt-get >/dev/null 2>&1; then
  if [[ "${ENGINE_ONLY}" == "false" ]] && dpkg -s docker-desktop >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then
    echo "[Step 2/7] Unified Docker Desktop + Compose already installed."
    # Still make sure no competing native docker.service is left running alongside Desktop
    if systemctl is-active --quiet docker.service 2>/dev/null; then
      echo "  [WARN] Native docker.service is running alongside Docker Desktop."
      if confirm_sudo "stop and disable duplicate native docker.service so only Docker Desktop runs"; then
        sudo systemctl disable --now docker.service docker.socket 2>/dev/null || true
      fi
    fi
    systemctl --user start docker-desktop 2>/dev/null || true
    if docker context ls --format '{{.Name}}' 2>/dev/null | grep -qx 'desktop-linux'; then
      docker context use desktop-linux >/dev/null 2>&1 || true
    fi
  elif [[ "${ENGINE_ONLY}" == "true" ]] && command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then
    echo "[Step 2/7] Docker Engine + Compose already installed."
  else
    echo ""
    echo "[Step 2/7] Setting up single unified Docker instance..."
    if confirm_sudo "install unified Docker Desktop + Compose plugin (and disable any duplicate native docker.service)"; then
      install_unified_docker
    fi
  fi
fi

# ---------------------------------------------------------------------------
# 3. Tailscale client & tailnet join (HITL)
# ---------------------------------------------------------------------------
if [[ "${SKIP_TAILSCALE}" == "false" ]]; then
  if ! command -v tailscale >/dev/null 2>&1; then
    echo ""
    echo "[Step 3/7] Tailscale not installed."
    if confirm_sudo "install Tailscale client (official tailscale.com installer)"; then
      curl -fsSL https://tailscale.com/install.sh | sudo sh
    fi
  else
    echo "[Step 3/7] Tailscale already installed."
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
# 4. Core shop-node Python environment, .env, and offline pytest
# ---------------------------------------------------------------------------
echo ""
echo "[Step 4/7] Setting up Python environment, .env, and running offline tests..."
bash "${REPO_ROOT}/scripts/setup_shop_node.sh" "${PASS_ARGS[@]}"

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
# 5. Sync Wolf Logic + Codacy MCP server configs (Antigravity & VS Code)
# ---------------------------------------------------------------------------
echo ""
echo "[Step 5/7] Syncing MCP server configs from .env..."
python3 "${REPO_ROOT}/scripts/sync_mcp_configs.py"

# ---------------------------------------------------------------------------
# 6. Spin up Docker Compose stack (single unified Docker context)
# ---------------------------------------------------------------------------
if [[ "${SKIP_DOCKER}" == "false" ]] && command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then
  echo ""
  echo "[Step 6/7] Bringing up Docker Compose services (context: $(docker context show 2>/dev/null || echo default))..."
  if [[ "${FULL_COMPOSE}" == "true" ]]; then
    COMPOSE_CMD=(docker compose -f "${REPO_ROOT}/docker-compose.yml" -f "${REPO_ROOT}/docker-compose.bench.yml")
  else
    COMPOSE_CMD=(docker compose -f "${REPO_ROOT}/docker-compose.yml")
  fi

  if ! docker info >/dev/null 2>&1; then
    echo "  [NOTE] Docker daemon not reachable yet — open Docker Desktop once, then run:"
    if [[ "${FULL_COMPOSE}" == "true" ]]; then
      echo "    docker compose -f docker-compose.yml -f docker-compose.bench.yml up -d --build"
    else
      echo "    docker compose up -d pg ollama"
    fi
  else
    if [[ "${FULL_COMPOSE}" == "true" ]]; then
      "${COMPOSE_CMD[@]}" up -d --build
    else
      "${COMPOSE_CMD[@]}" up -d pg ollama
    fi
    "${COMPOSE_CMD[@]}" ps
  fi
fi

# ---------------------------------------------------------------------------
# 7. Install Cinnamon / FreeDesktop launcher
# ---------------------------------------------------------------------------
echo ""
echo "[Step 7/7] Installing LA Tech Bench Diagnosis desktop launcher..."
ICON_DIR="${HOME}/.local/share/icons"
APP_DIR="${HOME}/.local/share/applications"
ICON_TARGET="${ICON_DIR}/la-tech-diagnosis.svg"
DESKTOP_NAME="la-tech-diagnosis.desktop"

mkdir -p "${ICON_DIR}" "${APP_DIR}"
cp "${REPO_ROOT}/scripts/la-tech-icon.svg" "${ICON_TARGET}"
chmod +x "${REPO_ROOT}/scripts/launch_bench_ui.sh" "${REPO_ROOT}/scripts/latech-cli" "${REPO_ROOT}/install.sh" "${REPO_ROOT}/install.apple.sh"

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
fi

if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "${APP_DIR}" 2>/dev/null || true
fi

echo ""
echo "=== Linux Bench Install Complete ==="
echo "Active Docker context : $(docker context show 2>/dev/null || echo 'not started yet')"
echo "Launch native UI      : ${REPO_ROOT}/scripts/launch_bench_ui.sh"
echo "Container CLI wrapper : ${REPO_ROOT}/scripts/latech-cli --help"

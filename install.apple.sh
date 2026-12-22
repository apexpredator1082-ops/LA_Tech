#!/usr/bin/env bash
set -euo pipefail

# LA Tech Standalone Apple / macOS Bench One-Command Installer (MacBook Node)
# For Linux shop benches, run: ./install.sh
#
# Installs and wires up:
#   1. Homebrew + Xcode Command Line Tools + full Xcode / Apple Configurator 2 check
#   2. Apple & cross-platform read-only bench tools (libimobiledevice, usbmuxd,
#      android-platform-tools, smartmontools, uv, mas)
#   3. Single unified Docker Desktop for Mac (cask) — launches & locks context
#   4. Tailscale for Mac + optional tailnet status/join
#   5. Python environment (uv or conda-forge), .env check, and offline pytest
#   6. Wolf Logic + Codacy MCP server configs (Antigravity & VS Code)
#   7. Docker Compose stack (pg :5199 + ollama :11434; or --full-compose for app too)
#
# Usage:
#   ./install.apple.sh                 # Full macOS bench setup (recommended)
#   ./install.apple.sh --full-compose  # Also run the UI container in Docker Desktop
#   ./install.apple.sh --skip-docker   # Skip Docker Desktop install / Compose startup
#   ./install.apple.sh --skip-xcode    # Skip App Store Xcode / Configurator check
#   ./install.apple.sh --skip-tailscale # Skip Tailscale install

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "Non-macOS host detected ($(uname -s)) — delegating to ./install.sh..."
  exec bash "${REPO_ROOT}/install.sh" "$@"
fi

SKIP_DOCKER=false
SKIP_XCODE=false
SKIP_TAILSCALE=false
FULL_COMPOSE=false

for arg in "$@"; do
  case "$arg" in
    --skip-docker)    SKIP_DOCKER=true ;;
    --skip-xcode)     SKIP_XCODE=true ;;
    --skip-tailscale) SKIP_TAILSCALE=true ;;
    --full-compose)   FULL_COMPOSE=true ;;
    --help|-h)
      sed -n '4,23p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
  esac
done

echo "=== LA Tech // PS5Guys Apple Bench Installer (macOS) ==="
echo "Repo root: ${REPO_ROOT}"

# ---------------------------------------------------------------------------
# 1. Homebrew + Xcode CLI Tools + Read-Only Bench Hardware CLIs
# ---------------------------------------------------------------------------
echo ""
echo "[Step 1/7] Checking Homebrew, Xcode, and Apple bench hardware tools..."

if ! xcode-select -p >/dev/null 2>&1; then
  echo "  Triggering Xcode Command Line Tools install..."
  xcode-select --install || true
else
  echo "  [OK] Xcode CLI tools: $(xcode-select -p)"
fi

if ! command -v brew >/dev/null 2>&1; then
  echo "  Installing Homebrew..."
  NONINTERACTIVE=1 /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
  if [[ -x /opt/homebrew/bin/brew ]]; then
    eval "$(/opt/homebrew/bin/brew shellenv)"
  elif [[ -x /usr/local/bin/brew ]]; then
    eval "$(/usr/local/bin/brew shellenv)"
  fi
fi

BREW_FORMULAE=(
  libimobiledevice
  ideviceinstaller
  usbmuxd
  smartmontools
  uv
  mas
  python@3.13
)

for pkg in "${BREW_FORMULAE[@]}"; do
  if ! brew list --formula "${pkg}" >/dev/null 2>&1; then
    echo "  Installing formula: ${pkg}..."
    brew install "${pkg}" || true
  fi
done

if ! brew list --cask android-platform-tools >/dev/null 2>&1; then
  echo "  Installing cask: android-platform-tools (adb + fastboot)..."
  brew install --cask android-platform-tools || true
fi

if [[ "${SKIP_XCODE}" == "false" ]]; then
  if [[ -d "/Applications/Xcode.app" ]]; then
    echo "  [OK] Full Xcode installed at /Applications/Xcode.app"
  else
    echo "  [MacBook] Full Xcode not found in /Applications/Xcode.app."
    if command -v mas >/dev/null 2>&1 && mas account >/dev/null 2>&1; then
      echo "  Installing Xcode (497799835) and Apple Configurator 2 (1037126344) via App Store..."
      mas install 497799835 || true
      mas install 1037126344 || true
    else
      echo "  Sign into the Mac App Store, then run:"
      echo "    mas install 497799835   # Xcode"
      echo "    mas install 1037126344  # Apple Configurator 2 (DFU Revive)"
    fi
  fi
fi

# ---------------------------------------------------------------------------
# 2. Single Unified Docker Desktop for Mac (no duplicate Colima/Lima daemons)
# ---------------------------------------------------------------------------
if [[ "${SKIP_DOCKER}" == "false" ]]; then
  echo ""
  echo "[Step 2/7] Setting up single unified Docker Desktop for Mac..."
  if command -v colima >/dev/null 2>&1 && colima status >/dev/null 2>&1; then
    echo "  Stopping Colima so Docker Desktop is the single active Docker daemon..."
    colima stop || true
  fi
  if [[ ! -d "/Applications/Docker.app" ]]; then
    brew install --cask docker
  else
    echo "  [OK] Docker Desktop already installed at /Applications/Docker.app"
  fi

  open -a Docker || true
  echo "  Waiting for Docker Desktop daemon..."
  TRIES=0
  while (( TRIES < 45 )); do
    if docker info >/dev/null 2>&1; then
      break
    fi
    sleep 2
    TRIES=$((TRIES + 1))
  done

  if docker context ls --format '{{.Name}}' 2>/dev/null | grep -qx 'desktop-linux'; then
    docker context use desktop-linux >/dev/null 2>&1 || true
  fi
fi

# ---------------------------------------------------------------------------
# 3. Tailscale for Mac
# ---------------------------------------------------------------------------
if [[ "${SKIP_TAILSCALE}" == "false" ]]; then
  echo ""
  echo "[Step 3/7] Checking Tailscale for Mac..."
  if [[ ! -d "/Applications/Tailscale.app" ]] && ! command -v tailscale >/dev/null 2>&1; then
    brew install --cask tailscale || true
    open -a Tailscale || true
  else
    echo "  [OK] Tailscale already installed."
  fi
fi

# ---------------------------------------------------------------------------
# 4. Python environment (uv preferred, conda-forge supported) + .env + tests
# ---------------------------------------------------------------------------
echo ""
echo "[Step 4/7] Setting up Python environment and verifying offline tests..."
if [[ ! -f "${REPO_ROOT}/.env" && -f "${REPO_ROOT}/.env.example" ]]; then
  cp "${REPO_ROOT}/.env.example" "${REPO_ROOT}/.env"
  chmod 600 "${REPO_ROOT}/.env"
  echo "  Created .env from .env.example — drop your master latech.env here before going live."
fi

VENV_DIR="${REPO_ROOT}/.venv"
if command -v uv >/dev/null 2>&1; then
  if [[ ! -d "${VENV_DIR}" ]]; then
    uv venv --python 3.13 "${VENV_DIR}" || uv venv "${VENV_DIR}"
  fi
  uv pip install --python "${VENV_DIR}/bin/python" -r "${REPO_ROOT}/diagnosis/requirements.txt"
else
  python3 -m venv "${VENV_DIR}"
  "${VENV_DIR}/bin/pip" install --upgrade pip
  "${VENV_DIR}/bin/pip" install -r "${REPO_ROOT}/diagnosis/requirements.txt"
fi

echo "  Running offline pytest sanity check..."
"${VENV_DIR}/bin/python" -m pytest "${REPO_ROOT}/diagnosis/tests" -q -k "not test_every_subdirectory_has_agent_md"

# ---------------------------------------------------------------------------
# 5. Sync Wolf Logic + Codacy MCP server configs
# ---------------------------------------------------------------------------
echo ""
echo "[Step 5/7] Syncing MCP server configs from .env..."
"${VENV_DIR}/bin/python" "${REPO_ROOT}/scripts/sync_mcp_configs.py" || true

# ---------------------------------------------------------------------------
# 6. Spin up Docker Compose services (single unified Docker Desktop daemon)
# ---------------------------------------------------------------------------
if [[ "${SKIP_DOCKER}" == "false" ]] && command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
  echo ""
  echo "[Step 6/7] Starting Docker Compose stack..."
  if [[ "${FULL_COMPOSE}" == "true" ]]; then
    docker compose -f "${REPO_ROOT}/docker-compose.yml" up -d --build
  else
    # Recommended on MacBook: Postgres (:5199) + Ollama (:11434) in Docker Desktop,
    # native macOS bench app (:9110) so USB iOS/DFU/Xcode/ADB work natively without VM passthrough.
    docker compose -f "${REPO_ROOT}/docker-compose.yml" up -d pg ollama
  fi
  docker compose -f "${REPO_ROOT}/docker-compose.yml" ps
else
  echo "[Step 6/7] Skipping Compose startup (Docker Desktop not ready yet)."
fi

# ---------------------------------------------------------------------------
# 7. Final launch instructions
# ---------------------------------------------------------------------------
chmod +x "${REPO_ROOT}/install.apple.sh" "${REPO_ROOT}/scripts/latech-cli" "${REPO_ROOT}/scripts/launch_bench_ui.sh"

echo ""
echo "[Step 7/7] === Apple Bench Install Complete ==="
echo "Active Docker context : $(docker context show 2>/dev/null || echo 'not started yet')"
echo "Verify bench tools    : ${VENV_DIR}/bin/python -m diagnosis.cli tools"
echo "Start native Mac UI   : ${VENV_DIR}/bin/python -m diagnosis.cli serve --host 127.0.0.1 --port 9110"
echo "  (Note: on macOS, running the UI natively keeps USB/iOS/DFU/Xcode direct on macOS; Docker Desktop runs Postgres :5199 + Ollama :11434.)"

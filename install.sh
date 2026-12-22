#!/usr/bin/env bash
set -euo pipefail

# LA Tech Standalone Shop Node One-Command Installer (Debian Trixie / Cinnamon)
# Strictly user-space & HITL compliant (never runs sudo automatically).
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "=== LA Tech // PS5Guys Shop Node Installer ==="

# 1. Run core shop-node environment setup (la-tech conda env or .venv + deps + pytest)
bash "${REPO_ROOT}/scripts/setup_shop_node.sh" "$@"

# 2. Install LA Tech vector icon into user icon directory
ICON_DIR="${HOME}/.local/share/icons"
APP_DIR="${HOME}/.local/share/applications"
ICON_TARGET="${ICON_DIR}/la-tech-diagnosis.svg"
DESKTOP_NAME="la-tech-diagnosis.desktop"

mkdir -p "${ICON_DIR}" "${APP_DIR}"
cp "${REPO_ROOT}/scripts/la-tech-icon.svg" "${ICON_TARGET}"
chmod +x "${REPO_ROOT}/scripts/launch_bench_ui.sh" "${REPO_ROOT}/install.sh"

# 3. Render Cinnamon / FreeDesktop .desktop launcher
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
echo "[Launcher] Installed app menu entry: ${APP_DESKTOP}"

if [[ -d "${HOME}/Desktop" ]]; then
  USER_DESKTOP="${HOME}/Desktop/${DESKTOP_NAME}"
  render_desktop "${USER_DESKTOP}"
  if command -v gio >/dev/null 2>&1; then
    gio set "${USER_DESKTOP}" metadata::trusted true 2>/dev/null || true
  fi
  echo "[Launcher] Installed Cinnamon desktop icon: ${USER_DESKTOP}"
else
  echo "[Launcher] ~/Desktop not found — available in Cinnamon application menu."
fi

if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "${APP_DIR}" 2>/dev/null || true
fi

echo ""
echo "=== Install Complete ==="
echo "Double-click 'LA Tech Bench Diagnosis' on your Cinnamon Desktop (or open from Menu -> System/Utility)."
echo "Or launch from terminal: ${REPO_ROOT}/scripts/launch_bench_ui.sh"

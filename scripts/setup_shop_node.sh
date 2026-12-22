#!/usr/bin/env bash
set -euo pipefail

# LA Tech Standalone Shop Node Bootstrap (HITL compliant — never runs sudo automatically)
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
CONDA_ENV_NAME="la-tech"
VENV_DIR="${REPO_ROOT}/.venv"
RENDER_SYSTEMD=false
BIND_HOST="${LA_TECH_HOST:-127.0.0.1}"
BIND_PORT="${LA_TECH_PORT:-9110}"

for arg in "$@"; do
  case "$arg" in
    --render-systemd) RENDER_SYSTEMD=true ;;
    --lan) BIND_HOST="0.0.0.0" ;;
  esac
done

echo "=== LA Tech Shop Node Setup ==="
echo "Repo root: ${REPO_ROOT}"

install_py_reqs() {
  local py_bin="$1"
  if command -v uv >/dev/null 2>&1; then
    echo "[2/5] Installing Python dependencies via uv (fast)..."
    uv pip install --python "${py_bin}" -r "${REPO_ROOT}/diagnosis/requirements.txt" -q
  else
    echo "[2/5] Installing Python dependencies via pip..."
    "${py_bin}" -m pip install -r "${REPO_ROOT}/diagnosis/requirements.txt" -q
  fi
}

PYTHON_BIN=""
if command -v conda >/dev/null 2>&1; then
  CONDA_BASE="$(conda info --base)"
  if [[ -x "${CONDA_BASE}/envs/${CONDA_ENV_NAME}/bin/python" ]]; then
    echo "[1/5] Using existing conda-forge env '${CONDA_ENV_NAME}'..."
  else
    echo "[1/5] Creating conda-forge env '${CONDA_ENV_NAME}' from diagnosis/environment.yml..."
    conda env create -f "${REPO_ROOT}/diagnosis/environment.yml" -y \
      || conda create -n "${CONDA_ENV_NAME}" -c conda-forge --override-channels python=3.13 pip -y
  fi
  PYTHON_BIN="${CONDA_BASE}/envs/${CONDA_ENV_NAME}/bin/python"
  install_py_reqs "${PYTHON_BIN}"
else
  SYS_PY="$(command -v python3 || true)"
  if [[ -z "${SYS_PY}" ]]; then
    echo "ERROR: Neither conda nor python3 found. Install Miniforge (conda-forge) or uv/Python 3.10+ first." >&2
    exit 1
  fi
  if [[ ! -d "${VENV_DIR}" ]]; then
    if command -v uv >/dev/null 2>&1; then
      echo "[1/5] Creating fast virtual environment via uv at ${VENV_DIR}..."
      uv venv "${VENV_DIR}"
    else
      echo "[1/5] Conda not found — creating fallback virtual environment at ${VENV_DIR}..."
      "${SYS_PY}" -m venv "${VENV_DIR}"
    fi
  else
    echo "[1/5] Using existing virtual environment at ${VENV_DIR}."
  fi
  PYTHON_BIN="${VENV_DIR}/bin/python"
  install_py_reqs "${PYTHON_BIN}"
fi

echo "[3/5] Checking .env configuration..."
if [[ ! -f "${REPO_ROOT}/.env" && -f "${REPO_ROOT}/.env.example" ]]; then
  cp "${REPO_ROOT}/.env.example" "${REPO_ROOT}/.env"
  echo "  Created ${REPO_ROOT}/.env from .env.example — edit it to add your OLLAMA_API_KEY."
else
  echo "  Existing .env preserved."
fi

chmod +x "${REPO_ROOT}/diagnosis/la-diag" "${REPO_ROOT}/scripts/setup_shop_node.sh"

echo "[4/5] Checking OS diagnostic tools (read-only)..."
declare -A PKG_MAP=(
  [idevice_id]="libimobiledevice-utils usbmuxd"
  [adb]="android-tools-adb"
  [fastboot]="android-tools-fastboot"
  [lsusb]="usbutils"
  [smartctl]="smartmontools"
  [ddrescue]="gddrescue"
  [dmidecode]="dmidecode"
  [screen]="screen"
)
MISSING_PKGS=()
for bin_name in idevice_id adb fastboot lsusb smartctl ddrescue dmidecode screen; do
  if command -v "${bin_name}" >/dev/null 2>&1; then
    echo "  [OK]      ${bin_name} -> $(command -v "${bin_name}")"
  else
    echo "  [MISSING] ${bin_name}"
    MISSING_PKGS+=("${PKG_MAP[${bin_name}]}")
  fi
done

if [[ ${#MISSING_PKGS[@]} -gt 0 ]]; then
  echo ""
  echo "  Optional OS packages missing (HITL — run manually if needed on Debian/Ubuntu):"
  echo "    sudo apt update && sudo apt install -y ${MISSING_PKGS[*]}"
fi

echo "[5/5] Running offline test suite..."
PYTHONPATH="${REPO_ROOT}" "${PYTHON_BIN}" -m pytest -q "${REPO_ROOT}/diagnosis/tests/test_diagnosis.py"

if [[ "${RENDER_SYSTEMD}" == "true" ]]; then
  OUT_UNIT="${REPO_ROOT}/scripts/la-tech-diagnosis.service"
  sed \
    -e "s|__USER__|$(whoami)|g" \
    -e "s|__REPO_DIR__|${REPO_ROOT}|g" \
    -e "s|__BIND_HOST__|${BIND_HOST}|g" \
    -e "s|__PORT__|${BIND_PORT}|g" \
    "${REPO_ROOT}/scripts/la-tech-diagnosis.service.template" > "${OUT_UNIT}"
  echo ""
  echo "Rendered systemd unit at: ${OUT_UNIT}"
  echo "To install on the shop node (HITL):"
  echo "  sudo cp ${OUT_UNIT} /etc/systemd/system/la-tech-diagnosis.service"
  echo "  sudo systemctl daemon-reload && sudo systemctl enable --now la-tech-diagnosis"
fi

echo ""
echo "Setup complete! Start the bench console with:"
echo "  ${REPO_ROOT}/diagnosis/la-diag serve --host ${BIND_HOST} --port ${BIND_PORT}"

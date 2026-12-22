#!/usr/bin/env bash
set -euo pipefail

# LA Tech Bench Launcher — starts local FastAPI server if not running, then opens UI in browser.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

# Load optional .env for LA_TECH_HOST / LA_TECH_PORT
if [[ -f "${REPO_ROOT}/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "${REPO_ROOT}/.env"
  set +a
fi

BIND_HOST="${LA_TECH_HOST:-127.0.0.1}"
BIND_PORT="${LA_TECH_PORT:-8765}"
BROWSER_HOST="${BIND_HOST}"
if [[ "${BROWSER_HOST}" == "0.0.0.0" ]]; then
  BROWSER_HOST="127.0.0.1"
fi
BASE_URL="http://${BROWSER_HOST}:${BIND_PORT}"
HEALTH_URL="${BASE_URL}/api/health"
LOG_FILE="${REPO_ROOT}/diagnosis/logs/server.log"
mkdir -p "${REPO_ROOT}/diagnosis/logs"

is_healthy() {
  if command -v curl >/dev/null 2>&1; then
    curl -fsS --max-time 1 "${HEALTH_URL}" >/dev/null 2>&1
  else
    python3 -c "import urllib.request; urllib.request.urlopen('${HEALTH_URL}', timeout=1)" >/dev/null 2>&1
  fi
}

if ! is_healthy; then
  nohup "${REPO_ROOT}/diagnosis/la-diag" serve --host "${BIND_HOST}" --port "${BIND_PORT}" >> "${LOG_FILE}" 2>&1 &
  for _ in $(seq 1 32); do
    if is_healthy; then
      break
    fi
    sleep 0.25
  done
fi

# Prefer Chromium/Chrome app-mode window on Cinnamon for a clean bench app experience; fallback to xdg-open.
if command -v chromium >/dev/null 2>&1; then
  exec chromium --app="${BASE_URL}" >/dev/null 2>&1 &
elif command -v google-chrome >/dev/null 2>&1; then
  exec google-chrome --app="${BASE_URL}" >/dev/null 2>&1 &
elif command -v brave-browser >/dev/null 2>&1; then
  exec brave-browser --app="${BASE_URL}" >/dev/null 2>&1 &
elif command -v xdg-open >/dev/null 2>&1; then
  exec xdg-open "${BASE_URL}" >/dev/null 2>&1 &
else
  echo "LA Tech Diagnosis Console running at: ${BASE_URL}"
fi

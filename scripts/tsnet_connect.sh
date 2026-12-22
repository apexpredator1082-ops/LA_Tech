#!/usr/bin/env bash
set -euo pipefail

# LA Tech Tailscale join/rejoin (HITL: never runs sudo automatically; prints the command).
# Reads TAILSCALE_AUTH_KEY / TAILSCALE_TAILNET from repo .env.
#
# Usage:
#   ./scripts/tsnet_connect.sh            # check status, print join command if needed
#   ./scripts/tsnet_connect.sh --join     # actually join (asks for sudo password)

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

if [[ -f "${REPO_ROOT}/.env" ]]; then
  # shellcheck disable=SC1091
  set -a; source "${REPO_ROOT}/.env"; set +a
fi

TAILNET="${TAILSCALE_TAILNET:-}"
AUTH_KEY="${TAILSCALE_AUTH_KEY:-}"

if ! command -v tailscale >/dev/null 2>&1; then
  echo "tailscale is not installed. Install with: curl -fsSL https://tailscale.com/install.sh | sh"
  exit 1
fi

STATE="$(tailscale status --json 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin).get("BackendState","Unknown"))' 2>/dev/null || echo "Unknown")"

case "${STATE}" in
  Running)
    IP="$(tailscale ip -4 2>/dev/null | head -1)"
    HOST="$(tailscale status --json 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin).get("Self",{}).get("HostName","?"))' 2>/dev/null || echo "?")"
    echo "Already connected: ${HOST} (${IP})"
    echo "Bench UI over tailnet: http://${IP}:9110"
    ;;
  NeedsLogin|Starting|"Unknown")
    if [[ -z "${AUTH_KEY}" ]]; then
      echo "Not joined (state: ${STATE}) and TAILSCALE_AUTH_KEY is empty in .env."
      echo "Generate a key: login.tailscale.com -> Settings -> Keys -> Generate auth key"
      echo "Then either:"
      echo "  1. Add TAILSCALE_AUTH_KEY=<key> to .env and re-run: $0 --join"
      echo "  2. Or run interactively: sudo tailscale up --hostname=$(hostname)-la-tech"
      exit 2
    fi
    if [[ "${1:-}" == "--join" ]]; then
      echo "Joining tailnet${TAILNET:+ (expecting ${TAILNET})}..."
      # shellcheck disable=SC2024
      sudo tailscale up --authkey="${AUTH_KEY}" --hostname="$(hostname)-la-tech"
      echo "Joined: $(tailscale ip -4 2>/dev/null | head -1)"
    else
      echo "Not joined (state: ${STATE}). Run with --join to use the key from .env:"
      echo "  $0 --join"
    fi
    ;;
  *)
    echo "Tailscale state: ${STATE} — inspect with: tailscale status"
    ;;
esac

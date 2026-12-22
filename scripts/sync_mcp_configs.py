#!/usr/bin/env python3
"""Sync Wolf Logic & Codacy MCP server configs into Antigravity and VS Code user configs.

Reads tokens strictly from repo `.env` or environment variables (never hardcoded):
  - WOLF_MCP_BEARER_TOKEN -> alexandria, alexandria-embed, wolf-bot, wolf-hunt, wolf-whop
  - CODACY_ACCOUNT_TOKEN  -> codacy (@codacy/codacy-mcp)

Merges into existing JSON configs without clobbering unrelated servers, and writes
both files with 0600 permissions.
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
ANTIGRAVITY_MCP = Path.home() / ".gemini" / "config" / "mcp_config.json"
VSCODE_MCP = Path.home() / ".config" / "Code" / "User" / "mcp.json"

WOLF_MCP_ENDPOINTS: dict[str, str] = {
    "alexandria": "https://mcp.wolflogic-ai.com/mcp",
    "alexandria-embed": "https://mcp.wolflogic-ai.com/embed/mcp",
    "wolf-bot": "https://bot.wolflogic-ai.com/mcp/",
    "wolf-hunt": "https://wolf-mcp.wolflogic-ai.com/mcp",
    "wolf-whop": "https://wolf-mcp.wolflogic-ai.com/whop/mcp",
}


def _load_dotenv(env_path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not env_path.is_file():
        return values
    for raw in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        values[key.strip()] = val.strip().strip('"').strip("'")
    return values


def _read_json(path: Path, default: dict[str, Any]) -> dict[str, Any]:
    if not path.is_file():
        return dict(default)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else dict(default)
    except (json.JSONDecodeError, OSError):
        return dict(default)


def _write_json_secure(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    os.chmod(path, 0o600)


def main() -> int:
    dotenv = _load_dotenv(REPO_ROOT / ".env")
    wolf_token = os.environ.get("WOLF_MCP_BEARER_TOKEN") or dotenv.get("WOLF_MCP_BEARER_TOKEN", "")
    codacy_token = os.environ.get("CODACY_ACCOUNT_TOKEN") or dotenv.get("CODACY_ACCOUNT_TOKEN", "")

    if not wolf_token and not codacy_token:
        print("  [MCP] Neither WOLF_MCP_BEARER_TOKEN nor CODACY_ACCOUNT_TOKEN is set in .env — skipping MCP sync.")
        print("        Add them to .env and re-run: python3 scripts/sync_mcp_configs.py")
        return 0

    npx_bin = shutil.which("npx") or "npx"

    # 1. Antigravity (~/.gemini/config/mcp_config.json)
    agy_cfg = _read_json(ANTIGRAVITY_MCP, {"mcpServers": {}})
    agy_servers = agy_cfg.setdefault("mcpServers", {})

    # 2. VS Code (~/.config/Code/User/mcp.json)
    vscode_cfg = _read_json(VSCODE_MCP, {"servers": {}, "inputs": []})
    vscode_servers = vscode_cfg.setdefault("servers", {})
    vscode_cfg.setdefault("inputs", [])

    synced: list[str] = []

    if wolf_token:
        headers = {"Authorization": f"Bearer {wolf_token}"}
        for name, url in WOLF_MCP_ENDPOINTS.items():
            agy_servers[name] = {"disabled": False, "serverUrl": url, "headers": headers}
            vscode_servers[name] = {"type": "http", "url": url, "headers": headers}
            synced.append(name)

    if codacy_token:
        agy_servers["codacy"] = {
            "command": npx_bin,
            "args": ["-y", "@codacy/codacy-mcp"],
            "env": {"CODACY_ACCOUNT_TOKEN": codacy_token},
            "disabled": False,
        }
        vscode_servers["codacy"] = {
            "type": "stdio",
            "command": npx_bin,
            "args": ["-y", "@codacy/codacy-mcp"],
            "env": {"CODACY_ACCOUNT_TOKEN": codacy_token},
        }
        synced.append("codacy")

    _write_json_secure(ANTIGRAVITY_MCP, agy_cfg)
    _write_json_secure(VSCODE_MCP, vscode_cfg)
    print(f"  [MCP] Synced ({', '.join(synced)}) -> {ANTIGRAVITY_MCP} and {VSCODE_MCP}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

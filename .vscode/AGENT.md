# LA Tech Subagent Playbook — VS Code Workspace Config

- **Parent Protocol:** `../AGENT.md`
- **Scope:** `.vscode/` — developer convenience launch & task configurations (`launch.json`, `tasks.json`) for running the read-only FastAPI bench console, `pytest`, tool readiness check, and `./install.sh`.
- **Compliance:** STRICT (Read-Only Default).

## Rules
1. Never store API keys, tokens, or machine-specific home paths in `.vscode/` files (use `${workspaceFolder}` and `.env`).
2. Keep all tasks strictly read-only and HITL-compliant (never invoke `sudo` or destructive commands).

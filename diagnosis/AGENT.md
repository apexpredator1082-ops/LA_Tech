# LA Tech Subagent Playbook — Diagnosis Package & CLI

- **Parent Protocol:** `../AGENT.md`
- **Scope:** Top-level Python package (`diagnosis/`) and `la-diag` CLI entrypoint orchestrating read-only hardware/software intake across iOS, macOS, Android, PC, PS5, and Data Recovery.
- **Compliance:** STRICT (Read-Only Default).

## Rules
1. Require a customer Work Order # (or QR payload) before running any diagnostic triage.
2. Route all external subprocesses through `diagnosis.core.safety.run_readonly` so every command is validated, SHA-256 hashed, and audit-logged.
3. Keep `la-diag` portable across shop nodes (no hardcoded user home paths).
4. Never invoke `sudo`, destructive disk tools, or device-flashing commands.

# LA Tech Subagent Playbook — Automated Test Suite

- **Parent Protocol:** `../../AGENT.md`
- **Scope:** `diagnosis/tests/` — offline-safe `pytest` regression suite covering safety guardrails, parallel triage, work-order intake, manuals engine, Ollama client, and FastAPI UI.
- **Compliance:** STRICT (Read-Only & Offline-Safe).

## Rules
1. Never touch real customer block devices, USB phones, or live external APIs during `pytest` runs — mock subprocesses and HTTP calls cleanly.
2. Maintain regression tests for every `AGENT.md` prohibition (`FORBIDDEN_BINARIES`, `-o rw`, 1.5x capacity HALT, identifier mismatch HALT, and subdirectory `AGENT.md` coverage).
3. Always use `tmp_path` for temporary audit logs and test images.

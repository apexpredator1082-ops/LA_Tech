# LA Tech Subagent Playbook — Core Engine, Safety, Manuals & AI

- **Parent Protocol:** `../../AGENT.md`
- **Scope:** `diagnosis/core/` — read-only command guardrails (`safety.py`), thread-safe JSONL audit logging (`audit.py`), `.env` config (`config.py`), parallel runner (`runner.py`), work-order/pipeline contract (`pipeline.py`), hardware replacement manuals (`manuals.py`), and optional Ollama AI synthesis (`ai_triage.py`).
- **Compliance:** STRICT (Zero-Destruction Mandate).

## Guardrails
1. Never weaken `FORBIDDEN_BINARIES`, `FORBIDDEN_TOKENS`, `MIN_RECOVERY_SPACE_FACTOR` (`1.5x`), or `IO_ERROR_MARKERS` in `safety.py`.
2. Keep `AuditLogger.record()` atomic and fsynced across parallel triage threads.
3. Load secrets (`OLLAMA_API_KEY`) strictly from environment / gitignored `.env` — never log, print, or commit API keys.
4. Keep hardware manual lookups (`manuals.py`) read-only with strict path-traversal protection for local PDFs.

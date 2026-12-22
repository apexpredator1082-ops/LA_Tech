# LA Tech Subagent Playbook — Backend Services

- **Parent Protocol:** `../AGENT.md`
- **Scope:** `diagnosis/backend/` — backend-only logic layer: AI triage engine ensemble,
  engine auth/readiness, and any future server-side services (pipeline sync, persistence,
  scheduling). Platform triage modules stay in their own platform subdirectories; shared
  models/safety remain in `diagnosis/core/`.

## Rules
1. Analysis-only AI contract: every engine call carries the AGENT.md zero-destruction guard.
2. Engine isolation: one failed engine never aborts the ensemble; report per-engine `ok`/`error`.
3. Auth dual-path: API-key (httpx REST) first, OAuth bench-agent CLI fallback; never log secrets.
4. Keep `diagnosis/core/` import-compatibility stable — `core/ai_triage.py` re-exports this
   package so the UI/CLI/tests keep their existing import paths.

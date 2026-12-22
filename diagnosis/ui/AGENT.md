# LA Tech Subagent Playbook — FastAPI Web UI & Server Registry

- **Parent Protocol:** `../../AGENT.md`
- **Scope:** `diagnosis/ui/` — self-contained FastAPI bench console (`app.py`) and server target registry (`servers.py`) styled in the LA Tech / `ps5guys.com` palette (`#C1383A`, `#1d1d1f`, `#272727`, `#FDC700`, `#34A853`).
- **Compliance:** STRICT (Read-Only Default).

## UI & API Guardrails
1. Enforce the gated Work Order Intake workflow (`POST /api/work-orders/resolve` -> lock active WO -> unlock platform scans).
2. Keep the Web UI 100% self-contained with zero external CDN dependencies so it works offline on the shop node.
3. Never expose raw `.env` secrets (`OLLAMA_API_KEY`) in `/api/health` or any UI template.
4. Keep all API endpoints strictly read-only with respect to customer devices and media.

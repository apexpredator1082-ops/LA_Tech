# LA Tech Subagent Playbook — Frontend UI Assets (`ui/`)

- **Parent Protocol:** `../AGENT.md`
- **Scope:** Top-level standalone frontend assets (`index.html`, `styles.css`, `app.js`) served directly by FastAPI (`diagnosis/ui/app.py`) at `/` and `/static/*`.
- **Compliance:** STRICT (Read-Only Bench Intake & Offline-Capable).

## Rules
1. Maintain the LA Tech / `ps5guys.com` brand palette (`#C1383A`, `#a62c2e`, `#1d1d1f`, `#272727`, `#f7f8fa`, `#FDC700`, `#34A853`, `#4285F4`).
2. Keep zero external CDN or npm build dependencies so the UI loads instantaneously offline on the shop node.
3. Always require a Work Order # before unlocking platform scans and prominently display the reported failure ("Looking For") and **No Corrections Until Timeline Approved** gate.

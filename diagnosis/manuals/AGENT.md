# LA Tech Subagent Playbook — Local Hardware Replacement Manuals

- **Parent Protocol:** `../../AGENT.md`
- **Scope:** `diagnosis/manuals/` — drop-in local library for shop-curated PDF/Markdown hardware replacement manuals and schematics served read-only by `/api/manuals/local/{filename}`.
- **Compliance:** STRICT (Read-Only).

## Rules
1. Store only approved reference manuals (`.pdf`, `.md`, `.txt`, `.html`) in this directory.
2. Never store customer data, recovery images, or credentials here.
3. All file serving must enforce strict filename resolution inside this directory (no path traversal).

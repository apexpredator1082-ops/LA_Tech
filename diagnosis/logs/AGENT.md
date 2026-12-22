# LA Tech Subagent Playbook — Immutable Audit Logs & Reports

- **Parent Protocol:** `../../AGENT.md`
- **Scope:** `diagnosis/logs/` — local storage for append-only `*.audit.jsonl` trails, `*.report.json` intake snapshots, and cached iFixit manual JSON (`manuals_cache/`).
- **Compliance:** STRICT (Quarantine & Audit Integrity).

## Rules
1. Never truncate, edit, or delete existing `*.audit.jsonl` files.
2. Keep `*.jsonl`, `*.json`, and `manuals_cache/` gitignored so customer work-order data is never committed to git.
3. Do not expose this directory over public network shares or automated indexers.

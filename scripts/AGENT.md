# LA Tech Subagent Playbook — Shop Node Bootstrap & Service Scripts

- **Parent Protocol:** `../AGENT.md`
- **Scope:** `scripts/` — idempotent standalone shop-node setup (`setup_shop_node.sh`) and `systemd` unit template (`la-tech-diagnosis.service.template`).
- **Compliance:** STRICT (HITL & No Unapproved Privilege Escalation).

## Rules
1. Never invoke `sudo` automatically inside bootstrap scripts — print copy-pasteable `sudo apt install` or `systemd` install commands for human review and execution.
2. Never overwrite an existing `.env` file during setup; only scaffold from `.env.example` if `.env` does not exist.
3. Keep all scripts portable across any Linux username and checkout directory.

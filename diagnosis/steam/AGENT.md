# LA Tech Subagent Playbook — Steam / Steam Deck Diagnostics

- **Parent Protocol:** `../../AGENT.md`
- **Scope:** Read-only Steam client, library, and SteamOS triage on PC/Deck.
- **Compliance:** STRICT (Read-Only Default).

## Rapid Intake Workflow
1. Locate the Steam install (read-only path probe): `~/.local/share/Steam`, `~/.steam/*`, `/home/.steampipe`.
2. Parse `steamapps/libraryfolders.vdf` (text) → libraries; report per-library free space via psutil.
3. Count `steamapps/*.acf` manifests; flag obviously broken manifests read-only.
4. Tail `Steam/logs/` (bootstrap_log, console_log, content_log) for error signatures — evidence only.
5. Detect SteamOS on the bench box via `/etc/os-release` and client version from the package manifest.

## Prohibited in Triage
- Never delete `depotcache/`, `downloading/`, `appcache/`, or any game data ("clear download cache"
  and "verify integrity" mutate state — suggestion only, and never executed without HITL approval).
- Never touch ` userdata/<account> `, rename, or repair Steam client files.

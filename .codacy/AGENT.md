# AGENT.md — Codacy Code-Review Bot Configuration

Static-analysis configuration only. No diagnosis logic lives here; nothing to
triage, nothing to mutate.

- `codacy.config.json` defines which Codacy tools run on pull requests.
- `codacy.config.baseline.json` is the pre-existing-violations snapshot; keep
  baselines to new code only — never widen them to excuse weakenings of
  `diagnosis/core/safety.py` or the AGENT.md zero-destruction mandate.
- These bot configs must never instruct changes that weaken read-only
  guardrails, forbid `LA_TECH_PG_DSN` hard-fail semantics, or auto-apply
  destructive fixes on branch protection.

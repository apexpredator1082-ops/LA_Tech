# AGENT.md — GitHub Meta Directory

Non-code GitHub configuration (workflows, instructions, PR templates). No
diagnosis logic lives here; nothing to triage, nothing to mutate.

- `.instructions.md` files are **agent prompts for code-review bots** (Codacy,
  Postman). They must never weaken `diagnosis/core/safety.py` guardrails or the
  AGENT.md zero-destruction mandate in any other directory.
- Do not commit secrets here — this directory is public in the open repo.

"""Compatibility re-export of the backend AI triage ensemble.

The implementation moved to `diagnosis/backend/ai_triage.py`; this shim keeps the
import paths stable for the UI, CLI, tests, and any bench agent that already
imports `diagnosis.core.ai_triage`. New backend code should import from
`diagnosis.backend` directly.
"""

from diagnosis.backend.ai_triage import (  # noqa: F401
    ANALYSIS_ONLY_GUARD,
    CLI_ENGINES,
    CLI_AUTH_FAILURE_MARKERS,
    HTTP_ENGINES,
    SYSTEM_PROMPT,
    _build_user_content,
    _http_engine_call,
    _probe_cli_login,
    engine_readiness,
    synthesize_triage_ensemble,
    synthesize_triage_with_cli,
    synthesize_triage_with_ollama,
)

__all__ = [
    "ANALYSIS_ONLY_GUARD",
    "CLI_ENGINES",
    "CLI_AUTH_FAILURE_MARKERS",
    "HTTP_ENGINES",
    "SYSTEM_PROMPT",
    "_build_user_content",
    "_http_engine_call",
    "_probe_cli_login",
    "engine_readiness",
    "synthesize_triage_ensemble",
    "synthesize_triage_with_cli",
    "synthesize_triage_with_ollama",
]

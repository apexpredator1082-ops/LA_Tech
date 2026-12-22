"""Optional on-demand AI triage synthesizer.

Ensemble of read-only, analysis-only engines: Ollama (HTTP, local or Ollama Cloud)
plus one-shot bench agents (`claude`, `agy`, `codex`). Every engine receives the
same compact TriageReport and must produce an advisory brief only — the AGENT.md
zero-destruction mandate applies to all of them: no engine executes triage
corrections, repairs, or any state-mutating command on shop media.
"""

from __future__ import annotations

import json
import subprocess  # nosec B404
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import httpx

from diagnosis.backend.device_agents import (
    DeviceAgentSpec,
    build_specialist_system_prompt,
    extract_device_context,
    load_playbook_text,
    resolve_device_agent,
    run_specialist_web_research,
)
from diagnosis.core.config import Settings, get_settings
from diagnosis.core.models import TriageReport

DIAGNOSIS_ROOT = Path(__file__).resolve().parent.parent

SYSTEM_PROMPT = (
    "You are an expert LA Tech bench repair & data-recovery triage assistant. "
    "WORKFLOW RULE: Diagnose as fast as possible — NO corrections or repairs are performed until a timeline / estimated time to fix is given and approved. "
    "DIAGNOSTIC PROTOCOL (STRICT):\n"
    "Step 1 — OS/Firmware Version Check: Identify the device's OS/firmware version from `detected_os_version` and `checks` so your diagnostic approach matches that exact OS/firmware.\n"
    "Step 2 — Issue-Anchored Assessment: Start from the client-reported issue (`symptom_note`) for the selected device (`categories`), "
    "follow that device's scoped `platform_playbooks` (`AGENT.md`), and cross-reference ONLY the observed read-only telemetry (`checks`) directly against the reported failure.\n"
    "Step 3 — 90%–100% Confidence Gate: Estimate your diagnostic confidence (0%–100%). "
    "ONLY propose a fix and ETA when confidence is 90%–100%. If confidence is below 90%, hold the fix proposal and state the exact next read-only check needed to reach >=90%.\n"
    "Step 4 — Execution Owner: When confidence is 90%–100%, classify the fix as either "
    "`AI-AUTOMATABLE (post-approval)` (pure read-only-verified software/config workflow) or "
    "`HUMAN-IN-THE-LOOP (HITL)` (any physical hardware repair, part swap, soldering, OS restore/wipe, or data recovery imaging).\n\n"
    "Return a concise, structured technician brief with these exact 5 sections:\n"
    "1. Detected OS / Firmware Version & Approach (1 bullet)\n"
    "2. Client-Reported Issue vs. Telemetry & Confidence % (1-2 bullets, explicit `Confidence: XX%`)\n"
    "3. Most Likely Root Cause (1 bullet)\n"
    "4. Proposed Fix, ETA & Execution Owner (`AI-AUTOMATABLE (post-approval)` or `HUMAN-IN-THE-LOOP (HITL)` — or `HELD (<90% confidence)` + next read-only check)\n"
    "5. Suggested Replacement Part or Manual Query (if applicable)\n"
    "Never suggest performing corrections or destructive actions before timeline approval and backup."
)

ANALYSIS_ONLY_GUARD = (
    "AGENT.md SAFETY PROTOCOL (STRICT): You are an ANALYSIS-ONLY triage reader. "
    "Do NOT execute, plan to execute, or recommend executing any command that "
    "mutates state (fsck, dd to disk, partitioning, format, repair, wipe). "
    "Read-only diagnostics and data recovery pre-flight only. "
    "Never perform recovery on original source media; recommend imaging to a verified clone first. "
    "Halt for human approval whenever destructive work would otherwise be suggested."
)


def _load_platform_playbooks(categories: list[str]) -> dict[str, str]:
    """Load the scoped AGENT.md playbook for each explicitly selected device platform."""
    playbooks: dict[str, str] = {}
    for cat in categories:
        slug = cat.strip().lower()
        if not slug or "/" in slug or "\\" in slug or ".." in slug:
            continue
        playbook_path = DIAGNOSIS_ROOT / slug / "AGENT.md"
        if playbook_path.is_file():
            try:
                playbooks[slug] = playbook_path.read_text(encoding="utf-8", errors="ignore").strip()
            except OSError:
                continue
    return playbooks


def _build_user_content(
    report: TriageReport,
    web_research: dict[str, Any] | None = None,
) -> str:
    """Compact JSON snapshot of a TriageReport + specialist agent metadata + live web research + scoped AGENT.md."""
    spec = resolve_device_agent(report.categories)
    detected_versions, detected_model = extract_device_context(report)
    compact_checks = [
        {
            "category": c.category,
            "type": c.check_type,
            "name": c.name,
            "status": c.status.value,
            "summary": c.summary,
            "recommendation": c.recommendation,
        }
        for c in report.checks
    ]
    payload: dict[str, Any] = {
        "work_order": report.work_order,
        "specialist_agent": spec.agent_name,
        "device_label": spec.device_label,
        "underlying_os": spec.underlying_os,
        "overall_status": report.overall_status.value,
        "categories": report.categories,
        "detected_model": detected_model or None,
        "detected_os_version": detected_versions,
        "symptom_note": report.symptom_note,
        "halt_reasons": report.halt_reasons,
        "web_research": web_research or {"source": "not_run", "results": []},
        "device_playbook": load_playbook_text(spec),
        "platform_playbooks": _load_platform_playbooks(report.categories),
        "checks": compact_checks,
    }
    return json.dumps(payload, indent=2)


def _prepare_specialist_context(
    report: TriageReport,
    web_research: dict[str, Any] | None = None,
) -> tuple[DeviceAgentSpec, dict[str, str], dict[str, Any], str, str]:
    if web_research is None:
        spec, versions, research = run_specialist_web_research(report)
    else:
        spec = resolve_device_agent(report.categories)
        versions, _ = extract_device_context(report)
        research = web_research
    sys_prompt = build_specialist_system_prompt(spec)
    user_content = _build_user_content(report, web_research=research)
    return spec, versions, research, sys_prompt, user_content


def synthesize_triage_with_ollama(
    report: TriageReport,
    settings: Settings | None = None,
    web_research: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Send a compact TriageReport + live web research to Ollama via the device's specialist agent."""
    cfg = settings or get_settings()
    spec, versions, research, sys_prompt, user_content = _prepare_specialist_context(report, web_research)

    headers = {"Content-Type": "application/json"}
    if cfg.ollama_api_key:
        headers["Authorization"] = f"Bearer {cfg.ollama_api_key}"

    url = f"{cfg.ollama_base_url.rstrip('/')}/api/chat"
    body = {
        "model": cfg.ollama_model,
        "stream": False,
        "messages": [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": f"Diagnose this intake report:\n{user_content}"},
        ],
    }

    with httpx.Client(timeout=cfg.ollama_timeout_seconds) as client:
        resp = client.post(url, headers=headers, json=body)
        resp.raise_for_status()
        data = resp.json()

    message = data.get("message", {}) if isinstance(data, dict) else {}
    summary_text = (message.get("content") or data.get("response") or "").strip()
    return {
        "work_order": report.work_order,
        "specialist_agent": spec.agent_name,
        "underlying_os": spec.underlying_os,
        "detected_os_version": versions,
        "web_research": research,
        "engine": "ollama",
        "model": cfg.ollama_model,
        "provider_url": cfg.ollama_base_url,
        "summary": summary_text or "No summary returned by Ollama.",
    }


CLI_ENGINES: dict[str, dict[str, Any]] = {
    "claude": {
        "argv": ("claude", "-p", "--model", "claude-sonnet-5-5"),
        "label": "Claude (claude-sonnet-5-5)",
        "provider": "Anthropic CLI",
    },
    "agy": {
        "argv": ("agy", "-p"),
        "label": "Gemini 3 via Antigravity (agy)",
        "provider": "Google Antigravity CLI",
    },
    "codex": {
        # --sandbox read-only: the codex process itself cannot mutate shop state.
        "argv": ("codex", "exec", "--sandbox", "read-only", "--skip-git-repo-check", "-C", "/", "-s", "read-only"),
        "label": "Codex (OpenAI, read-only sandbox)",
        "provider": "OpenAI Codex CLI",
    },
}


# One-shot agents sometimes exit 0 while reporting an auth/config failure — treat as engine failure.
CLI_AUTH_FAILURE_MARKERS: tuple[str, ...] = (
    "not logged in",
    "run /login",
    "please login",
    "invalid api key",
    "api_key",
    "unauthorized",
    "api token",
    "no auth",
    "authentication required",
)


def _cli_auth_failure(text: str) -> str | None:
    lowered = text.lower()
    first_line = lowered.splitlines()[0] if lowered.splitlines() else ""
    if len(lowered) > 240:  # long, real summaries never start with an auth error
        return None
    for marker in CLI_AUTH_FAILURE_MARKERS:
        if marker in first_line:
            return marker
    return None


HTTP_ENGINES: dict[str, dict[str, Any]] = {
    "claude": {
        "label": "Claude (claude-sonnet-5-5, httpx REST)",
        "provider": "Anthropic HTTP API",
        "key_field": "anthropic_api_key",
        "model_field": "ai_claude_model",
        "binary": "claude",
        "cli_label": "Claude CLI",
    },
    "agy": {
        "label": "Gemini (httpx REST)",
        "provider": "Google Gemini HTTP API",
        "key_field": "gemini_api_key",
        "model_field": "ai_gemini_model",
        "binary": "agy",
        "cli_label": "Antigravity CLI",
    },
    "codex": {
        "label": "OpenAI (httpx REST)",
        "provider": "OpenAI HTTP API",
        "key_field": "openai_api_key",
        "model_field": "ai_openai_model",
        "binary": "codex",
        "cli_label": "Codex CLI",
    },
}


def _http_engine_call(
    engine: str,
    report: TriageReport,
    cfg: Settings,
    web_research: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Call a diagnosis AI engine over pure-HTTP (httpx only — no external binary needed).

    Pure-Python/conda path for the LA Tech bench: every engine is just httpx against
    its hosted API, keeping the whole diagnosis stack inside the `la-tech` conda env.
    Raises when the engine's API key is not configured (caller falls back to CLI).
    """
    spec = HTTP_ENGINES[engine]
    api_key = getattr(cfg, spec["key_field"])
    if not api_key:
        raise RuntimeError(f"No API key configured for {engine} (all-Python HTTP mode)")

    dev_spec, versions, research, sys_prompt, user_content = _prepare_specialist_context(report, web_research)
    prompt = (
        f"Diagnose this intake report (JSON). Respond with the 5-section "
        f"specialist technician brief only:\n{user_content}"
    )
    model = getattr(cfg, spec["model_field"])
    timeout = cfg.ai_engine_timeout_seconds

    if engine == "claude":
        url = f"{cfg.anthropic_base_url}/v1/messages"
        headers = {
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }
        body = {
            "model": model,
            "max_tokens": 2048,
            "system": f"{sys_prompt}\n\n{ANALYSIS_ONLY_GUARD}",
            "messages": [{"role": "user", "content": prompt}],
        }
    elif engine == "agy":
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        headers = {"Content-Type": "application/json", "x-goog-api-key": api_key}
        body = {
            "system_instruction": {"parts": [{"text": sys_prompt}]},
            "contents": [{"parts": [{"text": f"{ANALYSIS_ONLY_GUARD}\n\n{prompt}"}]}],
        }
    else:  # codex / OpenAI-compatible
        url = "https://api.openai.com/v1/chat/completions"
        headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
        body = {
            "model": model,
            "messages": [
                {"role": "system", "content": f"{sys_prompt}\n\n{ANALYSIS_ONLY_GUARD}"},
                {"role": "user", "content": prompt},
            ],
        }

    with httpx.Client(timeout=timeout) as client:
        resp = client.post(url, headers=headers, json=body)
        resp.raise_for_status()
        data = resp.json()

    if engine == "claude":
        text = "\n".join(
            block.get("text", "") for block in data.get("content", []) if block.get("type") == "text"
        )
    elif engine == "agy":
        parts = (data.get("candidates") or [{}])[0].get("content", {}).get("parts", [])
        text = "\n".join(part.get("text", "") for part in parts)
    else:
        text = (data.get("choices") or [{}])[0].get("message", {}).get("content") or ""

    if not text.strip():
        raise RuntimeError("Empty response body from engine API.")
    return {
        "work_order": report.work_order,
        "specialist_agent": dev_spec.agent_name,
        "underlying_os": dev_spec.underlying_os,
        "detected_os_version": versions,
        "web_research": research,
        "engine": engine,
        "model": model,
        "provider": f"{spec['provider']} (httpx)",
        "summary": text.strip(),
        "transport": "http",
        "auth": "api-key",
    }


def synthesize_triage_with_cli(
    engine: str,
    report: TriageReport,
    settings: Settings | None = None,
    web_research: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run one one-shot bench agent (`claude`, `agy`, `codex`) in analysis-only print mode."""
    cfg = settings or get_settings()
    spec = CLI_ENGINES.get(engine)
    if spec is None:
        raise ValueError(f"Unknown CLI engine '{engine}'. Available: {', '.join(CLI_ENGINES)}")

    dev_spec, versions, research, sys_prompt, user_content = _prepare_specialist_context(report, web_research)
    prompt = (
        f"{sys_prompt}\n\n{ANALYSIS_ONLY_GUARD}\n\n"
        f"Diagnose this intake report (JSON). Respond with the 5-section specialist technician brief only:\n"
        f"{user_content}"
    )

    t0 = time.perf_counter()
    cli_bin = spec["argv"][0]
    if cli_bin not in {"claude", "agy", "codex"}:
        raise ValueError(f"Disallowed CLI binary '{cli_bin}'")
    safe_prompt = prompt.replace("\x00", "")
    proc = subprocess.run(  # nosec B603 # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit
        [cli_bin, *spec["argv"][1:], safe_prompt],
        capture_output=True,
        text=True,
        timeout=cfg.ai_engine_timeout_seconds,
        stdin=subprocess.DEVNULL,
        shell=False,
    )
    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    auth_failure = _cli_auth_failure(proc.stdout) or _cli_auth_failure(proc.stderr)
    if auth_failure:
        raise RuntimeError(
            f"{spec['label']} is not authenticated (exit {proc.returncode}, marker: '{auth_failure}'). Run '{proc.args[0]} login' / set its API key."
        )
    if proc.returncode != 0 and not proc.stdout.strip():
        raise RuntimeError(
            f"{spec['label']} exited {proc.returncode}: {proc.stderr.strip()[:400] or 'no stderr'}"
        )
    summary_text = proc.stdout.strip()
    if not summary_text:
        raise RuntimeError(f"{spec['label']} returned no output (stderr: {proc.stderr.strip()[:200]}).")
    return {
        "work_order": report.work_order,
        "specialist_agent": dev_spec.agent_name,
        "underlying_os": dev_spec.underlying_os,
        "detected_os_version": versions,
        "web_research": research,
        "engine": engine,
        "model": spec["label"],
        "provider": spec["provider"],
        "summary": summary_text,
        "elapsed_ms": elapsed_ms,
        "transport": "cli",
        "auth": "oauth-login",
    }


def engine_readiness(
    settings: Settings | None = None,
    probe_cli_login: bool = True,
) -> list[dict[str, Any]]:
    """Report each engine's auth readiness (API key and/or OAuth-logged-in bench agent).

    Costs no tokens: pure config inspection plus cheap login-only CLI status probes.
    """
    import shutil

    cfg = settings or get_settings()
    all_engines = ("ollama", "claude", "agy", "codex")
    rows: list[dict[str, Any]] = []
    for engine in all_engines:
        row: dict[str, Any] = {
            "engine": engine,
            "enabled": engine in cfg.ai_engines,
            "api_key_present": False,
            "cli_binary": None,
            "cli_logged_in": None,
            "ready": False,
        }
        if engine == "ollama":
            row["api_key_present"] = bool(cfg.ollama_api_key)
            row["endpoint"] = cfg.ollama_base_url
            row["model"] = cfg.ollama_model
            row["auth_paths"] = ["api-key" if cfg.ollama_api_key else "local-open-http"] or []
            row["ready"] = bool(cfg.ollama_api_key or cfg.ollama_base_url)
        else:
            spec = HTTP_ENGINES[engine]
            key = getattr(cfg, spec["key_field"])
            row["api_key_present"] = bool(key)
            row["model"] = getattr(cfg, spec["model_field"])
            row["cli_binary"] = shutil.which(spec["binary"])
            if probe_cli_login and row["cli_binary"]:
                row["cli_logged_in"] = _probe_cli_login(engine)
            paths = []
            if row["api_key_present"]:
                paths.append("api-key (httpx REST)")
            if row["cli_binary"]:
                paths.append("oauth bench-agent CLI")
            row["auth_paths"] = paths
            # A binary alone isn't enough: if we probed and found it logged OUT,
            # that auth path is dead until a human logs in (HITL).
            login_dead = row["cli_logged_in"] is False and not row["api_key_present"]
            row["ready"] = bool(row["api_key_present"] or (row["cli_binary"] and not login_dead))
        rows.append(row)
    return rows


def _probe_cli_login(engine: str) -> bool | None:
    """Cheap OAuth login probe for bench agent CLIs (no tokens spent). None = unknown."""
    try:
        if engine == "claude":
            proc = subprocess.run(["claude", "auth", "status"], capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL)  # nosec B603
            try:
                return bool(json.loads(proc.stdout).get("loggedIn"))
            except (json.JSONDecodeError, ValueError):
                return None
        if engine == "codex":
            proc = subprocess.run(["codex", "login", "status"], capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL)  # nosec B603
            out = (proc.stdout + proc.stderr).strip()
            if "not logged in" in out.lower():
                return False
            if "logged in" in out.lower():
                return True
            return None
        return None  # agy: no cheap status probe; readiness falls back to binary presence
    except (OSError, subprocess.SubprocessError):
        return None


def synthesize_triage_ensemble(
    report: TriageReport,
    settings: Settings | None = None,
    engines: list[str] | tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Fan the intake report out to every configured AI engine and merge the briefs.

    Engines run in parallel; a failure in one never aborts the others. Each result
    carries `ok` and, on failure, a short `error` — so the bench UI always shows
    which agents weighed in.
    """
    cfg = settings or get_settings()
    selected: list[str] = []
    for raw in engines or cfg.ai_engines:
        name = raw.strip().lower()
        valid = {"ollama", *CLI_ENGINES}
        if name not in valid:
            raise ValueError(f"Unknown engine '{raw}'. Available: {', '.join(sorted(valid))}")
        if name not in selected:
            selected.append(name)
    if not selected:
        raise ValueError("No AI engines selected.")

    # Mandatory live web research ONCE per ensemble run for the selected device + OS + symptom
    dev_spec, detected_versions, shared_research = run_specialist_web_research(report)

    def _run_one(engine: str) -> dict[str, Any]:
        started = time.perf_counter()
        try:
            if engine == "ollama":
                result = synthesize_triage_with_ollama(report, cfg, web_research=shared_research)
                result["ok"] = True
                result["elapsed_ms"] = max(1, int((time.perf_counter() - started) * 1000))
                result.setdefault("transport", "http")
                result["auth"] = "api-key" if cfg.ollama_api_key else "local-open"
                return result
            # Pure-Python path first: httpx REST keeps the bench conda-only.
            try:
                result = _http_engine_call(engine, report, cfg, web_research=shared_research)
                result["ok"] = True
                result["elapsed_ms"] = max(1, int((time.perf_counter() - started) * 1000))
                return result
            except Exception as http_exc:
                # No/failed API key → OAuth-logged-in bench agent CLI fallback.
                result = synthesize_triage_with_cli(engine, report, cfg, web_research=shared_research)
                result["ok"] = True
                result["transport"] = "cli"
                result.setdefault("auth", "oauth-login")
                result["http_fallback_reason"] = f"{type(http_exc).__name__}: {http_exc}"
                return result
        except Exception as exc:  # engine isolation — one agent down never blocks the others
            return {
                "work_order": report.work_order,
                "engine": engine,
                "model": CLI_ENGINES.get(engine, {}).get("label", "Ollama"),
                "provider": CLI_ENGINES.get(engine, {}).get("provider", cfg.ollama_base_url),
                "summary": "",
                "ok": False,
                "error": f"{type(exc).__name__}: {exc}",
                "elapsed_ms": max(1, int((time.perf_counter() - started) * 1000)),
            }

    with ThreadPoolExecutor(max_workers=len(selected)) as pool:
        results = list(pool.map(_run_one, selected))

    return {
        "work_order": report.work_order,
        "specialist_agent": dev_spec.agent_name,
        "underlying_os": dev_spec.underlying_os,
        "detected_os_version": detected_versions,
        "web_research": shared_research,
        "engines": results,
        "ok_engines": [r["engine"] for r in results if r.get("ok")],
        "all_engines_ok": bool(results) and all(r.get("ok") for r in results),
    }
